import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any
from app.core.config import settings
from app.ml.features import (
    FEATURE_NAMES,
    extract_features_at_timestamp,
    extract_title_features,
)

try:
    import joblib
    import numpy as np
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler
    HAS_ML_LIBS = True
except ImportError:
    joblib = None  # type: ignore
    np = None  # type: ignore
    RandomForestRegressor = None  # type: ignore
    Ridge = None  # type: ignore
    Pipeline = None  # type: ignore
    StandardScaler = None  # type: ignore
    HAS_ML_LIBS = False


class PredictionEngine:
    """
    Local Scikit-Learn Machine Learning Prediction Engine.
    Trains and evaluates Ridge Regression and Random Forest Regressor models
    on time-ordered historical observation pairs without data leakage, persists
    the best validated model artifact to MODELS_DIR, and forecasts 7-day
    popularity with uncertainty bounds and feature attribution.
    """

    def __init__(self, models_dir: Path | None = None):
        self.models_dir = models_dir or settings.MODELS_DIR
        try:
            self.models_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        self.artifact_path = self.models_dir / "popularity_forecaster.joblib"
        self.metadata_path = self.models_dir / "model_metadata.json"

        self.model: Any = (
            Pipeline([("scaler", StandardScaler()), ("regressor", Ridge(alpha=1.0))])
            if HAS_ML_LIBS
            else None
        )
        self.selected_algorithm: str = "baseline_heuristic"
        self.is_trained: bool = False
        self.model_version: str = "baseline_momentum_decay_v1"
        self.train_mae: float = 0.0
        self.train_rmse: float = 0.0
        self.val_mae: float | None = None
        self.val_rmse: float | None = None
        self.training_samples: int = 0
        self.evaluation_summary: dict[str, Any] = {}

        self._load_persisted_model()

    def _load_persisted_model(self) -> None:
        if HAS_ML_LIBS and self.artifact_path.exists() and self.metadata_path.exists():
            try:
                self.model = joblib.load(self.artifact_path)
                with open(self.metadata_path, "r", encoding="utf-8") as f:
                    meta = json.load(f)
                self.is_trained = bool(meta.get("is_trained", True))
                self.selected_algorithm = meta.get("selected_algorithm", "ridge")
                self.model_version = meta.get("model_version", "persisted_ml_v1")
                self.train_mae = float(meta.get("train_mae", 0.0))
                self.train_rmse = float(meta.get("train_rmse", 0.0))
                self.val_mae = meta.get("val_mae")
                self.val_rmse = meta.get("val_rmse")
                self.training_samples = int(meta.get("training_samples", 0))
                self.evaluation_summary = meta.get("evaluation_summary", {})
            except Exception:
                self.is_trained = False

    def _save_persisted_model(self) -> None:
        try:
            joblib.dump(self.model, self.artifact_path)
            meta = {
                "is_trained": self.is_trained,
                "selected_algorithm": self.selected_algorithm,
                "model_version": self.model_version,
                "train_mae": round(self.train_mae, 4),
                "train_rmse": round(self.train_rmse, 4),
                "val_mae": round(self.val_mae, 4) if self.val_mae is not None else None,
                "val_rmse": round(self.val_rmse, 4) if self.val_rmse is not None else None,
                "training_samples": self.training_samples,
                "feature_names": FEATURE_NAMES,
                "evaluation_summary": self.evaluation_summary,
                "trained_at_utc": datetime.utcnow().isoformat(),
            }
            with open(self.metadata_path, "w", encoding="utf-8") as f:
                json.dump(meta, f, indent=2)
        except Exception:
            # Serverless read-only filesystems should not crash in-memory training
            pass

    @staticmethod
    def build_historical_training_dataset(
        titles: list[Any],
        horizon_days: int = 7,
        tolerance_days: int = 2,
    ) -> tuple[Any, Any, list[datetime]]:
        """
        Prepare strictly time-ordered (X, y, timestamps) pairs from real
        HistoricalObservation records without future data leakage.
        """
        if not HAS_ML_LIBS:
            return [], [], []
        X_rows: list[list[float]] = []
        y_vals: list[float] = []
        anchor_times: list[datetime] = []

        for title in titles:
            obs_list = sorted(
                [
                    o
                    for o in (title.historical_observations or [])
                    if o.metric_name == "popularity_score"
                    and o.data_quality_status != "insufficient_data"
                ],
                key=lambda x: x.timestamp,
            )
            if len(obs_list) < 2:
                continue

            social_list = title.social_metrics or []

            for i, anchor in enumerate(obs_list):
                best_target = None
                best_diff = float("inf")
                for j in range(i + 1, len(obs_list)):
                    candidate = obs_list[j]
                    delta_days = (candidate.timestamp - anchor.timestamp).total_seconds() / 86400.0
                    diff = abs(delta_days - horizon_days)
                    if (
                        (horizon_days - tolerance_days)
                        <= delta_days
                        <= (horizon_days + tolerance_days)
                        and diff < best_diff
                    ):
                        best_diff = diff
                        best_target = candidate

                if best_target is None:
                    continue

                feat = extract_features_at_timestamp(
                    title=title,
                    historical_observations=obs_list[: i + 1],
                    social_metrics=social_list,
                    as_of_dt=anchor.timestamp,
                    override_current_score=anchor.metric_value,
                )
                X_rows.append([feat[name] for name in FEATURE_NAMES])
                y_vals.append(float(best_target.metric_value))
                anchor_times.append(anchor.timestamp)

        if not X_rows:
            return np.empty((0, len(FEATURE_NAMES))), np.empty((0,)), []

        # Chronological ordering for leak-free time validation
        order = np.argsort([dt.timestamp() for dt in anchor_times])
        X_arr = np.array(X_rows, dtype=float)[order]
        y_arr = np.array(y_vals, dtype=float)[order]
        ordered_times = [anchor_times[idx] for idx in order]
        return X_arr, y_arr, ordered_times

    def train_and_evaluate(
        self, X: Any, y: Any
    ) -> dict[str, Any]:
        """
        Train both Ridge Regression and Random Forest Regressor on chronologically ordered
        observations, evaluate on a temporal holdout split, select the stronger model,
        and persist the versioned model artifact.
        """
        if not HAS_ML_LIBS:
            return {
                "trained": False,
                "reason": "scikit-learn/numpy not installed in lightweight API runtime; ML training runs in GitHub Actions.",
            }
        n_samples = len(X)
        if n_samples < settings.MIN_TRAINING_SAMPLES:
            return {
                "trained": False,
                "reason": f"Insufficient historical training pairs ({n_samples} < {settings.MIN_TRAINING_SAMPLES}).",
            }

        if float(np.std(y)) == 0.0 and n_samples < 10:
            return {
                "trained": False,
                "reason": "Target popularity variance is zero; waiting for distinct multi-day observations.",
            }

        # Chronological 80/20 split (no random shuffling to avoid temporal leakage)
        split_idx = max(3, int(n_samples * 0.8))
        if split_idx >= n_samples:
            split_idx = max(1, n_samples - 1)

        X_tr, y_tr = X[:split_idx], y[:split_idx]
        X_val, y_val = X[split_idx:], y[split_idx:]

        candidates = {
            "ridge": Pipeline(
                [("scaler", StandardScaler()), ("regressor", Ridge(alpha=1.0))]
            ),
            "random_forest": RandomForestRegressor(
                n_estimators=100,
                max_depth=6,
                min_samples_leaf=2,
                random_state=42,
            ),
        }

        eval_results: dict[str, dict[str, float]] = {}
        best_name = "ridge"
        best_rmse = float("inf")

        for name, est in candidates.items():
            est.fit(X_tr, y_tr)
            val_preds = est.predict(X_val) if len(X_val) > 0 else est.predict(X_tr)
            val_true = y_val if len(X_val) > 0 else y_tr
            mae = float(np.mean(np.abs(val_preds - val_true)))
            rmse = float(np.sqrt(np.mean((val_preds - val_true) ** 2)))
            eval_results[name] = {
                "val_mae": round(mae, 4),
                "val_rmse": round(rmse, 4),
            }
            if rmse < best_rmse:
                best_rmse = rmse
                best_name = name

        # Refit winning algorithm on full dataset
        final_model = candidates[best_name]
        final_model.fit(X, y)
        full_preds = final_model.predict(X)

        self.model = final_model
        self.selected_algorithm = best_name
        self.is_trained = True
        self.training_samples = n_samples
        self.train_mae = float(np.mean(np.abs(full_preds - y)))
        self.train_rmse = float(np.sqrt(np.mean((full_preds - y) ** 2)))
        self.val_mae = eval_results[best_name]["val_mae"]
        self.val_rmse = eval_results[best_name]["val_rmse"]
        self.evaluation_summary = eval_results
        self.model_version = f"{best_name}_v{datetime.utcnow().strftime('%Y%m%d')}"

        self._save_persisted_model()
        return {
            "trained": True,
            "selected_algorithm": best_name,
            "model_version": self.model_version,
            "training_samples": n_samples,
            "val_mae": self.val_mae,
            "val_rmse": self.val_rmse,
            "evaluation_summary": eval_results,
        }

    def train_model(self, X_train: Any, y_train: Any) -> bool:
        """Backwards-compatible training method returning boolean status."""
        res = self.train_and_evaluate(X_train, y_train)
        return bool(res.get("trained"))

    def baseline_predict_7d(self, feat: dict[str, float]) -> dict[str, Any]:
        """
        Transparent fallback heuristic when < MIN_TRAINING_SAMPLES historical
        7-day pairs exist in the database yet.
        """
        curr = feat["current_score"]
        vel = feat["velocity"]
        is_upcoming = feat["is_upcoming"]
        is_ongoing = feat["is_ongoing"]
        days = feat["days_to_release"]
        post_cnt = feat["post_count"]

        contributions: dict[str, float] = {}
        delta = 0.0

        velocity_effect = max(-10.0, min(10.0, vel * 0.15))
        delta += velocity_effect
        contributions["Mention Velocity Momentum"] = round(velocity_effect, 2)

        if is_upcoming and 0 <= days <= 30:
            proximity_boost = (30.0 - days) * 0.25
            delta += proximity_boost
            contributions["Upcoming Release Proximity"] = round(proximity_boost, 2)

        if is_ongoing:
            broadcast_boost = 1.8
            delta += broadcast_boost
            contributions["Ongoing Episode Airing"] = round(broadcast_boost, 2)

        if curr > 60 and vel <= 0:
            decay = -((curr - 50.0) * 0.08)
            delta += decay
            contributions["Natural Decay / Mean Reversion"] = round(decay, 2)
        elif curr <= 30 and post_cnt > 20:
            breakout = 3.0
            delta += breakout
            contributions["Early Discussion Traction"] = round(breakout, 2)

        pred_score = max(0.0, min(100.0, curr + delta))
        pred_change = pred_score - curr

        uncertainty_half_width = 4.5
        lower = max(0.0, pred_score - uncertainty_half_width)
        upper = min(100.0, pred_score + uncertainty_half_width)

        return {
            "predicted_score": round(pred_score, 1),
            "predicted_change": round(pred_change, 1),
            "uncertainty_lower": round(lower, 1),
            "uncertainty_upper": round(upper, 1),
            "model_version": "baseline_momentum_decay_v1",
            "forecast_status": "baseline_insufficient_history",
            "contributing_factors": contributions,
        }

    def predict_7d(
        self, title, historical_observations=None, social_metrics=None
    ) -> dict[str, Any]:
        """Generate 7-day prediction for a title with transparent status."""
        feat = extract_title_features(title, historical_observations, social_metrics)

        # If title has insufficient current popularity data, communicate unavailability cleanly
        if (
            feat["current_score"] <= 0.0
            and float(getattr(title, "popularity_source_coverage", 0.0) or 0.0) <= 0.0
        ):
            return {
                "predicted_score": 0.0,
                "predicted_change": 0.0,
                "uncertainty_lower": 0.0,
                "uncertainty_upper": 0.0,
                "model_version": self.model_version,
                "forecast_status": "unavailable",
                "contributing_factors": {"Insufficient Historical Signals": 0.0},
            }

        if not self.is_trained or not HAS_ML_LIBS:
            return self.baseline_predict_7d(feat)

        try:
            x_vec = np.array([[feat[name] for name in FEATURE_NAMES]], dtype=float)
            raw_pred = float(self.model.predict(x_vec)[0])
            pred_score = max(0.0, min(100.0, raw_pred))
            curr = feat["current_score"]
            pred_change = pred_score - curr

            contributions: dict[str, float] = {}
            base_rmse = self.val_rmse if self.val_rmse is not None else self.train_rmse

            if self.selected_algorithm == "ridge" and hasattr(self.model, "named_steps"):
                scaler = self.model.named_steps["scaler"]
                reg = self.model.named_steps["regressor"]
                x_scaled = scaler.transform(x_vec)[0]
                for i, name in enumerate(FEATURE_NAMES):
                    impact = float(reg.coef_[i] * x_scaled[i])
                    if abs(impact) >= 0.2:
                        contributions[name.replace("_", " ").title()] = round(impact, 2)
                margin = max(2.5, base_rmse * 1.96)
            elif RandomForestRegressor is not None and isinstance(self.model, RandomForestRegressor):
                tree_preds = np.array(
                    [tree.predict(x_vec)[0] for tree in self.model.estimators_]
                )
                tree_std = float(np.std(tree_preds))
                margin = max(2.5, math.sqrt(base_rmse**2 + tree_std**2) * 1.96)
                importances = self.model.feature_importances_
                top_idx = np.argsort(importances)[::-1][:4]
                for i in top_idx:
                    if importances[i] > 0.01:
                        label = FEATURE_NAMES[i].replace("_", " ").title()
                        signed = round(float(importances[i] * pred_change), 2)
                        contributions[label] = signed if signed != 0.0 else round(float(importances[i] * 10.0), 2)
            else:
                margin = max(3.0, base_rmse * 1.5)

            return {
                "predicted_score": round(pred_score, 1),
                "predicted_change": round(pred_change, 1),
                "uncertainty_lower": round(max(0.0, pred_score - margin), 1),
                "uncertainty_upper": round(min(100.0, pred_score + margin), 1),
                "model_version": self.model_version,
                "forecast_status": "ml_trained",
                "contributing_factors": contributions
                or {"Model Baseline": round(pred_change, 2)},
            }
        except Exception:
            return self.baseline_predict_7d(feat)


prediction_engine = PredictionEngine()
