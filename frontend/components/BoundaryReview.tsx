"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLanguage } from "../lib/LanguageContext";
import { t } from "../lib/translations";
import { apiUrl } from "../lib/api";
import type { BallTrackData, BoundaryReviewData, BoundaryReviewRally, Match, Rally } from "../lib/types";

const PREVIEW_PADDING = 2.0;

function round2(value: number): number {
  return Math.round(value * 100) / 100;
}

function formatTime(seconds: number): string {
  const safe = Number.isFinite(seconds) ? Math.max(0, seconds) : 0;
  const minutes = Math.floor(safe / 60);
  const rest = (safe - minutes * 60).toFixed(2).padStart(5, "0");
  return `${minutes}:${rest}`;
}

function defaultReview(rally: Rally): BoundaryReviewRally {
  return {
    clip_start: rally.start_time,
    clip_end: rally.end_time,
    desired_start: rally.start_time,
    desired_end: rally.end_time,
    good: false,
    note: "",
  };
}

function TimeField({
  value,
  onCommit,
  className = "",
}: {
  value: number;
  onCommit: (value: number) => void;
  className?: string;
}) {
  const [text, setText] = useState(value.toFixed(2));

  useEffect(() => {
    setText(value.toFixed(2));
  }, [value]);

  const commit = () => {
    const parsed = Number(text);
    if (Number.isFinite(parsed)) {
      onCommit(parsed);
    } else {
      setText(value.toFixed(2));
    }
  };

  return (
    <input
      type="number"
      step="0.05"
      value={text}
      onChange={(e) => setText(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === "Enter") e.currentTarget.blur();
      }}
      className={`w-24 rounded-lg border border-white/10 bg-white/[0.06] px-2 py-1.5 text-sm text-white outline-none focus:border-pink-400/60 ${className}`}
    />
  );
}

export default function BoundaryReview() {
  const { language } = useLanguage();
  const [matches, setMatches] = useState<Match[]>([]);
  const [matchId, setMatchId] = useState<number | null>(null);
  const [rallies, setRallies] = useState<Rally[]>([]);
  const [reviews, setReviews] = useState<Record<string, BoundaryReviewRally>>({});
  const [currentRallyId, setCurrentRallyId] = useState<number | null>(null);
  const [loadingMatches, setLoadingMatches] = useState(true);
  const [loadingMatch, setLoadingMatch] = useState(false);
  const [loadingVideo, setLoadingVideo] = useState(false);
  const [saveState, setSaveState] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [error, setError] = useState<string | null>(null);
  const [currentTime, setCurrentTime] = useState(0);
  const [playingSelection, setPlayingSelection] = useState(false);
  const [showBallMarker, setShowBallMarker] = useState(true);
  const [ballTrack, setBallTrack] = useState<BallTrackData | null>(null);
  const [ballTrackLoading, setBallTrackLoading] = useState(false);
  const [ballTrackError, setBallTrackError] = useState(false);
  const [videoAspect, setVideoAspect] = useState<number | null>(null);

  const videoRef = useRef<HTMLVideoElement>(null);
  const saveTimerRef = useRef<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const response = await fetch(apiUrl("/api/matches"));
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data: Match[] = await response.json();
        if (cancelled) return;
        const completed = data
          .filter((m) => m.status === "completed")
          .sort((a, b) => b.id - a.id);
        setMatches(completed);
        setMatchId((current) => current ?? completed[0]?.id ?? null);
      } catch {
        if (!cancelled) setError(t(language, "review.error.matches"));
      } finally {
        if (!cancelled) setLoadingMatches(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [language]);

  useEffect(() => {
    if (matchId === null) return;
    let cancelled = false;
    setLoadingMatch(true);
    setError(null);
    setRallies([]);
    setReviews({});
    setCurrentRallyId(null);
    setSaveState("idle");
    setPlayingSelection(false);

    (async () => {
      try {
        const [ralliesResponse, reviewResponse] = await Promise.all([
          fetch(apiUrl(`/api/matches/${matchId}/rallies`)),
          fetch(apiUrl(`/api/boundary-review/${matchId}`)),
        ]);
        if (!ralliesResponse.ok) throw new Error(`HTTP ${ralliesResponse.status}`);
        const ralliesData = await ralliesResponse.json();
        let reviewData: BoundaryReviewData = { match_id: matchId, updated_at: null, rallies: {} };
        if (reviewResponse.ok) reviewData = await reviewResponse.json();
        if (cancelled) return;
        const list: Rally[] = (ralliesData.rallies ?? []).slice().sort(
          (a: Rally, b: Rally) => a.start_time - b.start_time
        );
        setRallies(list);
        setReviews(reviewData.rallies ?? {});
        setCurrentRallyId(list[0]?.id ?? null);
      } catch {
        if (!cancelled) setError(t(language, "review.error.rallies"));
      } finally {
        if (!cancelled) setLoadingMatch(false);
      }
    })();

    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [matchId]);

  const performSave = useCallback(
    async (targetMatchId: number, labels: Record<string, BoundaryReviewRally>) => {
      setSaveState("saving");
      try {
        const payload = {
          rallies: Object.fromEntries(
            Object.entries(labels).map(([id, review]) => [
              id,
              {
                desired_start: review.desired_start,
                desired_end: review.desired_end,
                good: review.good,
                note: review.note,
                end_type: review.end_type ?? null,
                throwback_start: review.throwback_start ?? null,
                not_a_rally: review.not_a_rally ?? false,
              },
            ])
          ),
        };
        const response = await fetch(apiUrl(`/api/boundary-review/${targetMatchId}`), {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        if (!response.ok) {
          const body = await response.json().catch(() => null);
          throw new Error(body?.detail ?? `HTTP ${response.status}`);
        }
        setError(null);
        setSaveState("saved");
      } catch (e) {
        setError(e instanceof Error ? e.message : t(language, "review.save.error"));
        setSaveState("error");
      }
    },
    [language]
  );

  const scheduleSave = (targetMatchId: number, labels: Record<string, BoundaryReviewRally>) => {
    if (saveTimerRef.current !== null) window.clearTimeout(saveTimerRef.current);
    setSaveState("saving");
    saveTimerRef.current = window.setTimeout(() => {
      saveTimerRef.current = null;
      void performSave(targetMatchId, labels);
    }, 450);
  };

  const currentMatch = useMemo(
    () => matches.find((m) => m.id === matchId) ?? null,
    [matches, matchId]
  );
  const currentRally = useMemo(
    () => rallies.find((r) => r.id === currentRallyId) ?? null,
    [rallies, currentRallyId]
  );
  const savedCurrent = currentRally ? reviews[String(currentRally.id)] : undefined;
  const currentReview = currentRally
    ? savedCurrent ?? defaultReview(currentRally)
    : null;
  const currentChanged =
    savedCurrent && currentRally
      ? Math.abs(savedCurrent.desired_start - currentRally.start_time) > 0.01 ||
        Math.abs(savedCurrent.desired_end - currentRally.end_time) > 0.01
      : false;

  const labeledCount = useMemo(
    () =>
      rallies.filter((r) => {
        const s = reviews[String(r.id)];
        return (
          s &&
          (s.good ||
            s.not_a_rally ||
            Math.abs(s.desired_start - r.start_time) > 0.01 ||
            Math.abs(s.desired_end - r.end_time) > 0.01)
        );
      }).length,
    [rallies, reviews]
  );

  const matchDuration = currentMatch?.duration ?? null;
  const previewStart = currentRally ? Math.max(0, currentRally.start_time - PREVIEW_PADDING) : 0;
  const previewEnd = currentRally
    ? Math.min(
        matchDuration && matchDuration > 0 ? matchDuration : currentRally.end_time + PREVIEW_PADDING,
        currentRally.end_time + PREVIEW_PADDING
      )
    : 0;
  const previewUrl =
    matchId !== null && currentRally
      ? `${apiUrl(`/api/boundary-review/${matchId}/rallies/${currentRally.id}/preview`)}?v=${Math.round(
          currentRally.start_time * 1000
        )}-${Math.round(currentRally.end_time * 1000)}`
      : "";

  useEffect(() => {
    if (!previewUrl) return;
    setLoadingVideo(true);
    setPlayingSelection(false);
    setVideoAspect(null);
  }, [previewUrl]);

  useEffect(() => {
    if (!showBallMarker || matchId === null || !currentRally) {
      setBallTrack(null);
      setBallTrackLoading(false);
      setBallTrackError(false);
      return;
    }
    let cancelled = false;
    const controller = new AbortController();
    setBallTrack(null);
    setBallTrackLoading(true);
    setBallTrackError(false);
    fetch(apiUrl(`/api/boundary-review/${matchId}/rallies/${currentRally.id}/ball-track`), {
      signal: controller.signal,
    })
      .then(async (response) => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        return (await response.json()) as BallTrackData;
      })
      .then((data) => {
        if (!cancelled) setBallTrack(data);
      })
      .catch((e) => {
        if (cancelled || (e instanceof DOMException && e.name === "AbortError")) return;
        setBallTrackError(true);
      })
      .finally(() => {
        if (!cancelled) setBallTrackLoading(false);
      });
    return () => {
      cancelled = true;
      controller.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [showBallMarker, matchId, currentRally?.id, currentRally?.start_time, currentRally?.end_time]);

  const ballMarkerPoint = useMemo(() => {
    if (!showBallMarker || !ballTrack || ballTrack.points.length === 0) return null;
    const step = ballTrack.step > 0 ? ballTrack.step : 0.1;
    const index = Math.max(
      0,
      Math.min(ballTrack.points.length - 1, Math.round(currentTime / step))
    );
    const point = ballTrack.points[index];
    if (!point || point.x === null || point.y === null) return null;
    return point;
  }, [showBallMarker, ballTrack, currentTime]);

  const updateReview = (patch: Partial<BoundaryReviewRally>) => {
    if (!currentRally || !currentReview || matchId === null) return;
    const key = String(currentRally.id);
    const updated: BoundaryReviewRally = {
      ...currentReview,
      clip_start: currentRally.start_time,
      clip_end: currentRally.end_time,
      ...patch,
      updated_at: new Date().toISOString(),
    };
    const next = { ...reviews, [key]: updated };
    setReviews(next);
    scheduleSave(matchId, next);
  };

  const setBoundary = (field: "start" | "end", value: number) => {
    if (!currentRally || !currentReview) return;
    const durationLimit = matchDuration && matchDuration > 0 ? matchDuration : Infinity;
    if (field === "start") {
      const max = Math.max(0, currentReview.desired_end - 0.05);
      const clamped = Math.min(Math.max(0, value), max);
      updateReview({ desired_start: round2(clamped), good: false });
    } else {
      const min = currentReview.desired_start + 0.05;
      const clamped = Math.min(Math.max(min, value), durationLimit);
      updateReview({ desired_end: round2(clamped), good: false });
    }
  };

  const seekTo = (relativeSeconds: number) => {
    const video = videoRef.current;
    if (!video) return;
    const max = Number.isFinite(video.duration) ? video.duration : Infinity;
    video.currentTime = Math.max(0, Math.min(relativeSeconds, max));
  };

  const togglePlay = () => {
    const video = videoRef.current;
    if (!video) return;
    if (video.paused) {
      setPlayingSelection(false);
      void video.play().catch(() => setPlayingSelection(false));
    } else {
      video.pause();
      setPlayingSelection(false);
    }
  };

  const togglePlaySelection = () => {
    const video = videoRef.current;
    if (!video || !currentReview) return;
    if (playingSelection) {
      video.pause();
      setPlayingSelection(false);
      return;
    }
    seekTo(currentReview.desired_start - previewStart);
    setPlayingSelection(true);
    void video.play().catch(() => setPlayingSelection(false));
  };

  const setBoundaryFromPlayhead = (field: "start" | "end") => {
    if (!currentReview) return;
    const video = videoRef.current;
    const abs = previewStart + (video?.currentTime ?? 0);
    setBoundary(field, abs);
  };

  const goToRally = (delta: number) => {
    if (rallies.length === 0) return;
    const index = rallies.findIndex((r) => r.id === currentRallyId);
    const next = rallies[Math.max(0, Math.min(rallies.length - 1, index + delta))];
    if (next && next.id !== currentRallyId) {
      setCurrentRallyId(next.id);
      setError(null);
    }
  };

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (
        target &&
        target.closest("input, textarea, select, button, a, video, [contenteditable='true']")
      ) {
        return;
      }
      if (event.code === "Space") {
        event.preventDefault();
        togglePlay();
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        seekTo((videoRef.current?.currentTime ?? 0) - (event.shiftKey ? 1 : 0.1));
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        seekTo((videoRef.current?.currentTime ?? 0) + (event.shiftKey ? 1 : 0.1));
      } else if (event.key === "[") {
        event.preventDefault();
        setBoundaryFromPlayhead("start");
      } else if (event.key === "]") {
        event.preventDefault();
        setBoundaryFromPlayhead("end");
      } else if (event.key.toLowerCase() === "g") {
        event.preventDefault();
        if (currentRally) {
          updateReview({
            desired_start: currentRally.start_time,
            desired_end: currentRally.end_time,
            good: true,
          });
        }
      } else if (event.key === "PageUp") {
        event.preventDefault();
        goToRally(-1);
      } else if (event.key === "PageDown") {
        event.preventDefault();
        goToRally(1);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  });

  const rangeSpan = Math.max(0.001, previewEnd - previewStart);
  const pct = (time: number) =>
    Math.max(0, Math.min(100, ((time - previewStart) / rangeSpan) * 100));
  const absTime = previewStart + currentTime;

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold text-white">{t(language, "review.title")}</h1>
          <p className="mt-1 max-w-3xl text-sm text-slate-400">
            {t(language, "review.description")}
          </p>
        </div>
        <div className="flex items-center gap-3">
          <label className="text-sm text-slate-400" htmlFor="review-match">
            {t(language, "review.match.select")}
          </label>
          <select
            id="review-match"
            value={matchId ?? ""}
            onChange={(e) => setMatchId(Number(e.target.value))}
            disabled={loadingMatches || matches.length === 0}
            className="rounded-lg border border-white/10 bg-white/[0.06] px-3 py-2 text-sm text-white outline-none focus:border-pink-400/60"
          >
            {matches.map((match) => (
              <option key={match.id} value={match.id} className="bg-[#101622]">
                #{match.id} — {match.custom_title || match.original_filename}
              </option>
            ))}
          </select>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-red-400/30 bg-red-400/10 px-4 py-3 text-sm text-red-200">
          {error}
        </div>
      )}

      {loadingMatches ? (
        <div className="text-sm text-slate-400">{t(language, "review.match.loading")}</div>
      ) : matches.length === 0 ? (
        <div className="rounded-xl border border-white/10 bg-white/[0.04] p-6 text-sm text-slate-400">
          {t(language, "review.no_matches")}
        </div>
      ) : loadingMatch ? (
        <div className="text-sm text-slate-400">{t(language, "review.loading")}</div>
      ) : rallies.length === 0 ? (
        <div className="rounded-xl border border-white/10 bg-white/[0.04] p-6 text-sm text-slate-400">
          {t(language, "review.no_rallies")}
        </div>
      ) : (
        <div className="grid gap-6 lg:grid-cols-[320px_1fr]">
          <aside className="rounded-2xl border border-white/10 bg-white/[0.04] p-3">
            <div className="mb-2 flex items-center justify-between px-1">
              <span className="text-sm font-semibold text-slate-200">
                {t(language, "review.rallies")} ({rallies.length})
              </span>
              <span className="text-xs text-emerald-300/80">
                {t(language, "review.labeled", { labeled: labeledCount, total: rallies.length })}
              </span>
              <span className="text-xs text-slate-500">
                {saveState === "saving"
                  ? t(language, "review.save.saving")
                  : saveState === "saved"
                    ? t(language, "review.save.saved")
                    : saveState === "error"
                      ? t(language, "review.save.error")
                      : t(language, "review.save.idle")}
              </span>
            </div>
            {saveState === "error" && matchId !== null && (
              <button
                onClick={() => void performSave(matchId, reviews)}
                className="mb-2 w-full rounded-lg border border-red-400/30 bg-red-400/10 px-2 py-1.5 text-xs text-red-200 hover:bg-red-400/20"
              >
                {t(language, "review.save.retry")}
              </button>
            )}
            <div className="max-h-[620px] space-y-1 overflow-y-auto pr-1">
              {rallies.map((rally, index) => {
                const saved = reviews[String(rally.id)];
                const adjusted =
                  saved &&
                  (Math.abs(saved.desired_start - rally.start_time) > 0.01 ||
                    Math.abs(saved.desired_end - rally.end_time) > 0.01);
                const active = rally.id === currentRallyId;
                return (
                  <button
                    key={rally.id}
                    onClick={() => {
                      setCurrentRallyId(rally.id);
                      setError(null);
                    }}
                    className={`w-full rounded-xl px-3 py-2 text-left transition ${
                      active
                        ? "bg-pink-400/15 ring-1 ring-pink-400/40"
                        : "hover:bg-white/[0.06]"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm font-medium text-slate-100">
                        {t(language, "review.rally", { index: index + 1 })}
                      </span>
                      <span
                        className={`text-xs ${
                          saved?.not_a_rally
                            ? "text-amber-300"
                            : saved?.good
                              ? "text-emerald-300"
                              : adjusted
                                ? "text-sky-300"
                                : "text-slate-500"
                        }`}
                      >
                        {saved?.not_a_rally
                          ? t(language, "review.status.not_rally")
                          : saved?.good
                            ? t(language, "review.status.good")
                            : adjusted
                              ? t(language, "review.status.adjusted")
                              : t(language, "review.status.unreviewed")}
                      </span>
                    </div>
                    <div className="mt-0.5 flex items-center justify-between gap-2 text-xs text-slate-400">
                      <span>
                        {formatTime(rally.start_time)} – {formatTime(rally.end_time)}
                      </span>
                      <span className="uppercase tracking-wide text-slate-500">
                        {rally.validation_status === "accepted"
                          ? t(language, "rally.status.accepted")
                          : rally.validation_status === "rejected"
                            ? t(language, "rally.status.rejected")
                            : t(language, "rally.status.review")}
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          </aside>

          {currentRally && currentReview && (
            <section className="rounded-2xl border border-white/10 bg-white/[0.04] p-4">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-lg font-semibold text-white">
                    {t(language, "review.rally", {
                      index: rallies.findIndex((r) => r.id === currentRally.id) + 1,
                    })}
                  </h2>
                  <p className="text-xs text-slate-400">
                    {t(language, "review.preview_range", {
                      start: formatTime(previewStart),
                      end: formatTime(previewEnd),
                    })}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <span className="rounded-lg bg-white/[0.07] px-2.5 py-1 text-xs text-slate-300">
                    {t(language, "review.playhead")}: {formatTime(absTime)}
                  </span>
                  {currentReview.good ? (
                    <span className="rounded-lg border border-emerald-400/30 bg-emerald-400/10 px-2.5 py-1 text-xs text-emerald-300">
                      {t(language, "review.status.good")}
                    </span>
                  ) : currentChanged ? (
                    <span className="rounded-lg border border-sky-400/30 bg-sky-400/10 px-2.5 py-1 text-xs text-sky-300">
                      {t(language, "review.status.adjusted")}
                    </span>
                  ) : (
                    <span className="rounded-lg border border-white/10 bg-white/[0.06] px-2.5 py-1 text-xs text-slate-400">
                      {t(language, "review.status.unreviewed")}
                    </span>
                  )}
                </div>
              </div>

              <div
                className="relative mx-auto w-full overflow-hidden rounded-xl border border-white/10 bg-black"
                style={
                  videoAspect
                    ? {
                        aspectRatio: `${videoAspect}`,
                        maxWidth: `${62 * videoAspect}vh`,
                      }
                    : undefined
                }
              >
                <video
                  key={`${matchId}-${currentRally.id}-${previewUrl}`}
                  ref={videoRef}
                  src={previewUrl}
                  controls
                  playsInline
                  preload="metadata"
                  className={videoAspect ? "h-full w-full object-contain" : "max-h-[62vh] w-full"}
                  onLoadedMetadata={() => {
                    const video = videoRef.current;
                    if (video) {
                      if (video.videoWidth > 0 && video.videoHeight > 0) {
                        setVideoAspect(video.videoWidth / video.videoHeight);
                      }
                      const rel = Math.max(0, currentReview.desired_start - previewStart);
                      const max = Number.isFinite(video.duration) ? video.duration : rel;
                      video.currentTime = Math.min(rel, max);
                    }
                    setCurrentTime(Math.max(0, currentReview.desired_start - previewStart));
                    setLoadingVideo(false);
                  }}
                  onTimeUpdate={() => {
                    const video = videoRef.current;
                    if (!video) return;
                    setCurrentTime(video.currentTime);
                    if (
                      playingSelection &&
                      previewStart + video.currentTime >= currentReview.desired_end
                    ) {
                      video.pause();
                      setPlayingSelection(false);
                    }
                  }}
                  onPause={() => setPlayingSelection(false)}
                  onError={() => {
                    setLoadingVideo(false);
                    setError(t(language, "review.error.preview"));
                  }}
                />
                {showBallMarker && ballMarkerPoint && (
                  <div
                    className="pointer-events-none absolute z-10 flex -translate-x-1/2 -translate-y-1/2 flex-col items-center"
                    style={{
                      left: `${ballMarkerPoint.x! * 100}%`,
                      top: `${ballMarkerPoint.y! * 100}%`,
                    }}
                  >
                    <div className="relative flex h-10 w-10 items-center justify-center">
                      <div className="absolute inset-0 rounded-full border-2 border-yellow-300 shadow-[0_0_12px_rgba(253,224,71,0.95)]" />
                      <div className="absolute left-1/2 top-0 h-2 w-0.5 -translate-x-1/2 bg-yellow-300" />
                      <div className="absolute bottom-0 left-1/2 h-2 w-0.5 -translate-x-1/2 bg-yellow-300" />
                      <div className="absolute left-0 top-1/2 h-0.5 w-2 -translate-y-1/2 bg-yellow-300" />
                      <div className="absolute right-0 top-1/2 h-0.5 w-2 -translate-y-1/2 bg-yellow-300" />
                      <div className="h-1.5 w-1.5 rounded-full bg-yellow-300" />
                    </div>
                    <span className="mt-0.5 rounded bg-black/75 px-1.5 py-0.5 text-[10px] font-medium text-yellow-200">
                      ML {Math.round((ballMarkerPoint.conf ?? 0) * 100)}%
                    </span>
                  </div>
                )}
              </div>
              {loadingVideo && (
                <div className="mt-1 text-xs text-slate-400">
                  {t(language, "review.loading_video")}
                </div>
              )}
              {showBallMarker && (
                <div className="mt-1 text-xs">
                  {ballTrackLoading ? (
                    <span className="text-yellow-300/80">
                      {t(language, "review.ball_marker.loading")}
                    </span>
                  ) : ballTrackError ? (
                    <span className="text-red-400">{t(language, "review.ball_marker.error")}</span>
                  ) : ballTrack && ballMarkerPoint ? (
                    <span className="text-yellow-200">
                      {t(language, "review.ball_marker.detected", {
                        conf: `${Math.round((ballMarkerPoint.conf ?? 0) * 100)}%`,
                      })}
                    </span>
                  ) : ballTrack ? (
                    <span className="text-slate-400">{t(language, "review.ball_marker.none")}</span>
                  ) : null}
                </div>
              )}

              <div className="mt-3">
                <div className="relative h-3 overflow-hidden rounded-full bg-white/10">
                  <div
                    className="absolute top-0 h-full bg-slate-400/30"
                    style={{
                      left: `${pct(currentRally.start_time)}%`,
                      width: `${Math.max(0.5, pct(currentRally.end_time) - pct(currentRally.start_time))}%`,
                    }}
                  />
                  <div
                    className="absolute top-0 h-full border-x border-emerald-300/80 bg-emerald-400/25"
                    style={{
                      left: `${pct(currentReview.desired_start)}%`,
                      width: `${Math.max(0.5, pct(currentReview.desired_end) - pct(currentReview.desired_start))}%`,
                    }}
                  />
                  <div
                    className="absolute top-0 h-full w-0.5 bg-pink-300"
                    style={{ left: `${pct(absTime)}%` }}
                  />
                </div>
                <div className="mt-1 flex justify-between text-[11px] text-slate-500">
                  <span>{formatTime(previewStart)}</span>
                  <span>{formatTime(previewEnd)}</span>
                </div>
              </div>

              <div className="mt-4 flex flex-wrap gap-2">
                <button
                  onClick={togglePlay}
                  className="rounded-lg bg-white/[0.08] px-3 py-2 text-sm text-slate-100 hover:bg-white/[0.14]"
                >
                  {t(language, "review.play_pause")}
                </button>
                <button
                  onClick={togglePlaySelection}
                  className="rounded-lg bg-white/[0.08] px-3 py-2 text-sm text-slate-100 hover:bg-white/[0.14]"
                >
                  {playingSelection
                    ? t(language, "review.stop")
                    : t(language, "review.play_selection")}
                </button>
                <button
                  onClick={() => seekTo((videoRef.current?.currentTime ?? 0) - 1)}
                  className="rounded-lg bg-white/[0.08] px-3 py-2 text-sm text-slate-100 hover:bg-white/[0.14]"
                >
                  {t(language, "review.back_1s")}
                </button>
                <button
                  onClick={() => seekTo((videoRef.current?.currentTime ?? 0) + 1)}
                  className="rounded-lg bg-white/[0.08] px-3 py-2 text-sm text-slate-100 hover:bg-white/[0.14]"
                >
                  {t(language, "review.forward_1s")}
                </button>
                <button
                  onClick={() => seekTo((videoRef.current?.currentTime ?? 0) - 0.1)}
                  className="rounded-lg bg-white/[0.08] px-3 py-2 text-sm text-slate-100 hover:bg-white/[0.14]"
                >
                  {t(language, "review.back_step")}
                </button>
                <button
                  onClick={() => seekTo((videoRef.current?.currentTime ?? 0) + 0.1)}
                  className="rounded-lg bg-white/[0.08] px-3 py-2 text-sm text-slate-100 hover:bg-white/[0.14]"
                >
                  {t(language, "review.forward_step")}
                </button>
                <button
                  onClick={() => setShowBallMarker((visible) => !visible)}
                  className={`flex items-center gap-2 rounded-lg px-3 py-2 text-sm transition ${
                    showBallMarker
                      ? "border border-yellow-400/40 bg-yellow-400/15 text-yellow-200"
                      : "bg-white/[0.08] text-slate-300 hover:bg-white/[0.14]"
                  }`}
                  title={t(language, "review.ball_marker")}
                >
                  <span
                    className={`inline-block h-2.5 w-2.5 rounded-full ${
                      showBallMarker
                        ? "bg-yellow-300 shadow-[0_0_8px_rgba(253,224,71,0.9)]"
                        : "bg-slate-500"
                    }`}
                  />
                  {t(language, "review.ball_marker")}
                </button>
              </div>

              <div className="mt-4 grid gap-4 md:grid-cols-2">
                <div className="rounded-xl border border-white/10 bg-black/20 p-3">
                  <div className="mb-2 text-xs uppercase tracking-wide text-slate-500">
                    {t(language, "review.current_clip")}
                  </div>
                  <div className="text-sm text-slate-200">
                    {formatTime(currentRally.start_time)} – {formatTime(currentRally.end_time)}
                  </div>
                  <div className="mt-1 text-xs text-slate-400">
                    {t(language, "review.desired_clip")}
                  </div>
                  <div className="mt-2 flex flex-wrap items-center gap-2">
                    <label className="flex items-center gap-1.5 text-xs text-slate-400">
                      {t(language, "review.start")}
                      <TimeField
                        value={currentReview.desired_start}
                        onCommit={(value) => setBoundary("start", value)}
                      />
                    </label>
                    <label className="flex items-center gap-1.5 text-xs text-slate-400">
                      {t(language, "review.end")}
                      <TimeField
                        value={currentReview.desired_end}
                        onCommit={(value) => setBoundary("end", value)}
                      />
                    </label>
                  </div>
                  <div className="mt-2 text-xs text-slate-500">
                    {t(language, "review.desired_duration", {
                      duration: (currentReview.desired_end - currentReview.desired_start).toFixed(2),
                    })}
                  </div>
                </div>

                <div className="space-y-2">
                  <div className="flex flex-wrap gap-2">
                    <button
                      onClick={() => setBoundaryFromPlayhead("start")}
                      className="rounded-lg border border-pink-400/40 bg-pink-400/10 px-3 py-2 text-sm text-pink-100 hover:bg-pink-400/20"
                    >
                      {t(language, "review.set_start")}
                    </button>
                    <button
                      onClick={() => setBoundaryFromPlayhead("end")}
                      className="rounded-lg border border-pink-400/40 bg-pink-400/10 px-3 py-2 text-sm text-pink-100 hover:bg-pink-400/20"
                    >
                      {t(language, "review.set_end")}
                    </button>
                    <button
                      onClick={() =>
                        updateReview({
                          desired_start: currentRally.start_time,
                          desired_end: currentRally.end_time,
                          good: true,
                        })
                      }
                      className={`rounded-lg px-3 py-2 text-sm transition ${
                        currentReview.good
                          ? "border border-emerald-400/50 bg-emerald-400/20 text-emerald-200"
                          : "border border-emerald-400/30 bg-emerald-400/10 text-emerald-200 hover:bg-emerald-400/20"
                      }`}
                    >
                      {t(language, "review.good_asis")}
                    </button>
                    <button
                      onClick={() =>
                        updateReview({
                          desired_start: currentRally.start_time,
                          desired_end: currentRally.end_time,
                          good: false,
                        })
                      }
                      className="rounded-lg bg-white/[0.06] px-3 py-2 text-sm text-slate-300 hover:bg-white/[0.12]"
                    >
                      {t(language, "review.reset")}
                    </button>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <label className="flex items-center gap-1.5 text-xs text-slate-400">
                      {t(language, "review.end_type")}
                      <select
                        value={currentReview.end_type ?? ""}
                        onChange={(e) =>
                          updateReview({ end_type: e.target.value || null })
                        }
                        className="rounded-lg border border-white/10 bg-white/[0.06] px-2 py-1.5 text-sm text-white outline-none focus:border-pink-400/60"
                      >
                        <option value="" className="bg-[#101622]">
                          {t(language, "review.end_type.unknown")}
                        </option>
                        {(["net", "out", "missed", "winner", "let"] as const).map((kind) => (
                          <option key={kind} value={kind} className="bg-[#101622]">
                            {t(language, `review.end_type.${kind}`)}
                          </option>
                        ))}
                      </select>
                    </label>
                    <button
                      onClick={() => updateReview({ throwback_start: round2(absTime) })}
                      className="rounded-lg bg-white/[0.08] px-3 py-2 text-xs text-slate-100 hover:bg-white/[0.14]"
                      title={t(language, "review.throwback.title")}
                    >
                      {t(language, "review.throwback")}
                    </button>
                    {currentReview.throwback_start != null && (
                      <button
                        onClick={() => updateReview({ throwback_start: null })}
                        className="rounded-lg bg-white/[0.06] px-2 py-2 text-xs text-slate-400 hover:bg-white/[0.12]"
                      >
                        ✕ {formatTime(currentReview.throwback_start)}
                      </button>
                    )}
                  </div>
                  <label className="flex w-fit items-center gap-2 text-xs text-slate-400">
                    <input
                      type="checkbox"
                      checked={currentReview.not_a_rally ?? false}
                      onChange={(e) => updateReview({ not_a_rally: e.target.checked })}
                      className="h-4 w-4 accent-pink-400"
                    />
                    {t(language, "review.not_a_rally")}
                  </label>
                  <label className="block text-xs text-slate-400" htmlFor="review-note">
                    {t(language, "review.note")}
                  </label>
                  <textarea
                    id="review-note"
                    rows={3}
                    value={currentReview.note}
                    onChange={(e) => updateReview({ note: e.target.value })}
                    placeholder={t(language, "review.note_placeholder")}
                    className="w-full resize-y rounded-lg border border-white/10 bg-white/[0.06] px-3 py-2 text-sm text-white outline-none placeholder:text-slate-500 focus:border-pink-400/60"
                  />
                </div>
              </div>

              <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-white/10 pt-3">
                <div className="flex gap-2">
                  <button
                    onClick={() => goToRally(-1)}
                    className="rounded-lg bg-white/[0.08] px-3 py-2 text-sm text-slate-100 hover:bg-white/[0.14]"
                  >
                    ← {t(language, "review.prev")}
                  </button>
                  <button
                    onClick={() => goToRally(1)}
                    className="rounded-lg bg-white/[0.08] px-3 py-2 text-sm text-slate-100 hover:bg-white/[0.14]"
                  >
                    {t(language, "review.next")} →
                  </button>
                </div>
                <span className="text-xs text-slate-500">
                  {t(language, "review.shortcuts")}
                </span>
              </div>
              <p className="mt-2 text-xs text-slate-500">
                {t(language, "review.source_notice")}
              </p>
            </section>
          )}
        </div>
      )}
    </div>
  );
}
