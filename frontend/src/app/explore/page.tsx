"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import {
  Search,
  Compass,
  ArrowUpRight,
  ArrowDownRight,
  AlertCircle,
  RefreshCw,
} from "lucide-react";
import { fetchTitles, TitleSummary } from "@/lib/api";

const POPULAR_GENRES = [
  "",
  "Action",
  "Adventure",
  "Comedy",
  "Drama",
  "Fantasy",
  "Horror",
  "Mystery",
  "Romance",
  "Sci-Fi",
  "Thriller",
];

export default function ExplorePage() {
  const [titles, setTitles] = useState<TitleSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [selectedType, setSelectedType] = useState<string>("all");
  const [selectedStatus, setSelectedStatus] = useState<string>("all");
  const [selectedGenre, setSelectedGenre] = useState<string>("");
  const [yearFrom, setYearFrom] = useState<number>(1995);
  const [yearTo, setYearTo] = useState<string>("");
  const [sortBy, setSortBy] = useState<string>("popularity");

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const parsedYearTo = yearTo.trim() ? Number(yearTo) : undefined;
      const data = await fetchTitles({
        type: selectedType === "all" ? undefined : selectedType,
        status: selectedStatus === "all" ? undefined : selectedStatus,
        year_from: yearFrom,
        year_to: parsedYearTo && !Number.isNaN(parsedYearTo) ? parsedYearTo : undefined,
        genre: selectedGenre || undefined,
        search: search || undefined,
        sort_by: sortBy,
        limit: 100,
      });
      setTitles(data);
    } catch (err: any) {
      console.error("Explore load error:", err);
      setError(err.message || "Failed to connect to the Cinemax backend service.");
      setTitles([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    const timer = setTimeout(() => {
      load();
    }, 250);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedType, selectedStatus, selectedGenre, yearFrom, yearTo, search, sortBy]);

  return (
    <div className="space-y-8">
      {/* Explorer Header */}
      <div className="border-b border-cinemax-border pb-6 space-y-2">
        <h1 className="text-3xl font-black text-white tracking-tight flex items-center gap-3">
          <Compass className="w-8 h-8 text-blue-500" />
          Entertainment Catalog Explorer
        </h1>
        <p className="text-slate-400 text-sm max-w-2xl">
          Multi-source database covering movies, TV series, and anime from January 1, 1995 to latest releases and announced titles.
        </p>
      </div>

      {/* Filter and Search Controls */}
      <div className="glass-panel rounded-xl p-5 border border-cinemax-border space-y-4">
        {/* Search Bar */}
        <div className="relative">
          <Search className="w-4 h-4 absolute left-3.5 top-3.5 text-slate-400" />
          <input
            type="text"
            placeholder="Search by title, original title, or aliases..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="w-full pl-10 pr-4 py-2.5 rounded-lg bg-slate-900/90 border border-slate-700/80 text-white placeholder-slate-500 text-sm focus:outline-none focus:border-blue-500"
          />
        </div>

        {/* Category & Status Pills */}
        <div className="flex flex-wrap items-center justify-between gap-4 pt-2 border-t border-slate-800">
          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            <span className="text-slate-400 font-semibold mr-1">Category:</span>
            {[
              { id: "all", label: "All" },
              { id: "movie", label: "Movies" },
              { id: "tv", label: "TV Series" },
              { id: "anime", label: "Anime" },
            ].map((t) => (
              <button
                key={t.id}
                onClick={() => setSelectedType(t.id)}
                className={`px-3 py-1.5 rounded-lg font-medium transition-colors ${
                  selectedType === t.id
                    ? "bg-blue-600 text-white"
                    : "bg-slate-900 text-slate-400 hover:text-white border border-slate-800"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>

          <div className="flex flex-wrap items-center gap-1.5 text-xs">
            <span className="text-slate-400 font-semibold mr-1">Status:</span>
            {[
              { id: "all", label: "All" },
              { id: "released", label: "Released" },
              { id: "ongoing", label: "Ongoing" },
              { id: "completed", label: "Completed" },
              { id: "upcoming", label: "Upcoming" },
            ].map((s) => (
              <button
                key={s.id}
                onClick={() => setSelectedStatus(s.id)}
                className={`px-3 py-1.5 rounded-lg font-medium transition-colors ${
                  selectedStatus === s.id
                    ? "bg-indigo-600 text-white"
                    : "bg-slate-900 text-slate-400 hover:text-white border border-slate-800"
                }`}
              >
                {s.label}
              </button>
            ))}
          </div>
        </div>

        {/* Genre, Year Range, and Sort Row */}
        <div className="flex flex-wrap items-center justify-between gap-4 pt-2 border-t border-slate-800/80 text-xs">
          <div className="flex flex-wrap items-center gap-3">
            <div className="flex items-center gap-2">
              <span className="text-slate-400 font-semibold">Genre:</span>
              <select
                value={selectedGenre}
                onChange={(e) => setSelectedGenre(e.target.value)}
                className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white text-xs focus:outline-none focus:border-blue-500"
              >
                <option value="">All Genres</option>
                {POPULAR_GENRES.filter(Boolean).map((g) => (
                  <option key={g} value={g}>
                    {g}
                  </option>
                ))}
              </select>
            </div>

            <div className="flex items-center gap-2">
              <span className="text-slate-400 font-semibold">Years:</span>
              <input
                type="number"
                min={1995}
                max={2030}
                value={yearFrom}
                onChange={(e) => setYearFrom(Math.max(1995, Number(e.target.value) || 1995))}
                className="w-20 bg-slate-900 border border-slate-700 rounded-lg px-2 py-1.5 text-white font-mono text-xs focus:outline-none focus:border-blue-500"
                aria-label="Release year from"
              />
              <span className="text-slate-500">to</span>
              <input
                type="number"
                min={1995}
                max={2035}
                placeholder="Present"
                value={yearTo}
                onChange={(e) => setYearTo(e.target.value)}
                className="w-24 bg-slate-900 border border-slate-700 rounded-lg px-2 py-1.5 text-white font-mono text-xs focus:outline-none focus:border-blue-500"
                aria-label="Release year to"
              />
            </div>
          </div>

          <div className="flex items-center gap-2">
            <span className="text-slate-400 font-semibold">Sort:</span>
            <select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value)}
              className="bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white text-xs focus:outline-none focus:border-blue-500"
            >
              <option value="popularity">Popularity Score</option>
              <option value="velocity">Growth Velocity</option>
              <option value="release_date">Release Date</option>
              <option value="rating">Highest Normalized Rating</option>
            </select>
          </div>
        </div>
      </div>

      {/* Results Count */}
      {!error && (
        <div className="text-xs text-slate-400 font-mono">
          Showing <strong>{titles.length}</strong> matching titles
        </div>
      )}

      {/* Grid / States */}
      {loading ? (
        <div className="py-20 text-center text-slate-400 text-sm">
          <div className="inline-block animate-spin rounded-full h-8 w-8 border-b-2 border-blue-500 mb-3"></div>
          <p>Loading titles catalog...</p>
        </div>
      ) : error ? (
        <div className="glass-panel p-8 rounded-xl border border-red-500/30 bg-red-500/5 text-center space-y-4 max-w-xl mx-auto my-8">
          <div className="inline-flex items-center justify-center w-12 h-12 rounded-full bg-red-500/20 text-red-400">
            <AlertCircle className="w-6 h-6" />
          </div>
          <div className="space-y-1">
            <h3 className="text-white font-bold text-lg">Backend Service Unavailable</h3>
            <p className="text-slate-400 text-sm">{error}</p>
          </div>
          <p className="text-slate-500 text-xs">
            Make sure your Cinemax backend is running and <code className="text-slate-400">NEXT_PUBLIC_API_URL</code> or <code className="text-slate-400">BACKEND_URL</code> is properly configured.
          </p>
          <div>
            <button
              onClick={() => load()}
              className="inline-flex items-center gap-2 px-4 py-2 bg-blue-600 hover:bg-blue-500 text-white rounded-lg text-xs font-semibold transition-colors"
            >
              <RefreshCw className="w-3.5 h-3.5" />
              Retry Connection
            </button>
          </div>
        </div>
      ) : titles.length === 0 ? (
        <div className="glass-panel p-12 rounded-xl border border-cinemax-border text-center space-y-2 max-w-md mx-auto my-12">
          <p className="text-white font-semibold">No Matching Titles</p>
          <p className="text-slate-400 text-sm">
            No entertainment titles found matching your search or filter criteria. Try broadening your filter range or clearing the search bar.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4 gap-6">
          {titles.map((title) => (
            <Link
              key={title.id}
              href={`/title/${title.id}`}
              className="glass-panel group rounded-xl overflow-hidden hover:border-blue-500/50 hover:shadow-xl transition-all flex flex-col"
            >
              <div className="relative aspect-[2/3] bg-slate-950 overflow-hidden">
                {title.poster_url ? (
                  <img
                    src={title.poster_url}
                    alt={title.canonical_title}
                    className="w-full h-full object-cover group-hover:scale-105 transition-transform duration-300"
                    loading="lazy"
                  />
                ) : (
                  <div className="w-full h-full flex items-center justify-center text-slate-600 text-xs font-mono">
                    No Poster Available
                  </div>
                )}

                <div className="absolute top-2.5 right-2.5 bg-slate-950/90 backdrop-blur-md border border-slate-700/80 px-2.5 py-1 rounded-lg text-xs font-mono font-bold text-blue-400">
                  Pop: <span className="text-white text-sm">{title.current_popularity_score?.toFixed(1)}</span>
                </div>

                <div className="absolute bottom-2.5 left-2.5 bg-slate-900/90 backdrop-blur-md border border-slate-700/80 px-2 py-0.5 rounded text-[10px] font-semibold tracking-wider text-slate-300 uppercase">
                  {title.type.replace("_", " ")}
                </div>
              </div>

              <div className="p-4 flex-1 flex flex-col justify-between space-y-3">
                <div>
                  <h3 className="font-bold text-white text-base line-clamp-1 group-hover:text-blue-400 transition-colors">
                    {title.canonical_title}
                  </h3>
                  <div className="flex items-center gap-2 text-xs text-slate-400 mt-1">
                    <span>{title.release_year || "TBA"}</span>
                    {title.formatted_runtime && (
                      <>
                        <span>•</span>
                        <span>{title.formatted_runtime}</span>
                      </>
                    )}
                    <span>•</span>
                    <span className="capitalize">{title.content_status}</span>
                  </div>
                </div>

                <div className="flex items-center justify-between text-xs pt-2 border-t border-slate-800/80">
                  <div className="flex items-center gap-1 font-mono text-xs">
                    {title.popularity_growth_velocity >= 0 ? (
                      <span className="text-emerald-400 flex items-center">
                        <ArrowUpRight className="w-3.5 h-3.5" />
                        +{title.popularity_growth_velocity.toFixed(1)}%
                      </span>
                    ) : (
                      <span className="text-ruby flex items-center">
                        <ArrowDownRight className="w-3.5 h-3.5" />
                        {title.popularity_growth_velocity.toFixed(1)}%
                      </span>
                    )}
                  </div>
                  <span className="text-[11px] text-slate-400 truncate max-w-[120px]">
                    {title.genres.slice(0, 2).join(", ")}
                  </span>
                </div>
              </div>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
