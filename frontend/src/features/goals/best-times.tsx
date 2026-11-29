/**
 * Best times on Analytics, done honestly: each channel against its own usual over 90 days, a time
 * rated only after five posts went out then, and a plain "no time stands out" when that is so.
 * Channels still learning point at the brand's times.
 */
import { useQuery } from "@tanstack/react-query";
import type { components } from "@/api/schema";
import { useBrand } from "@/app/session";
import { Skeleton } from "@/components/ui/skeleton";
import { api, unwrap } from "@/lib/api";
import { PlatformMark } from "@/lib/platforms";
import { cn } from "@/lib/utils";

type S = components["schemas"];
type Slot = S["BestTimeSlot"];
type Summary = S["BestTimesSummary"];

const DAY = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export const useBestTimes = (b: number) => useQuery({
  queryKey: ["best-times", b],
  queryFn: async () => unwrap(await api.GET("/brands/{brand_id}/best-times", { params: { path: { brand_id: b } } })),
});

const when = (s: Slot) => `${DAY[s.weekday]} ${String(s.hour).padStart(2, "0")}:00`;
const pct = (v: number) => `${v >= 1 ? "+" : "−"}${Math.abs(Math.round((v - 1) * 100))}%`;

function Slots({ summary, standsOut }: { summary: Summary; standsOut: number }) {
  return (
    <ul className="flex flex-wrap gap-1.5">
      {summary.slots.map((s, i) => {
        const lead = i === 0 && summary.clear;
        const above = s.vs_usual * 100 - 100 >= standsOut;
        return (
          <li key={`${s.weekday}-${s.hour}`} title={`The typical post at this time does ${pct(s.vs_usual).replace("−", "")} ${s.vs_usual >= 1 ? "better" : "worse"} than the usual (${s.posts} posts)`} className={cn("rounded-control border px-2 py-1 text-xs", lead ? "border-brand/50 bg-brand-soft" : "border-line")}>
            <span className="font-medium tnum">{when(s)}</span>
            <span className={cn("ml-1.5 tnum", above ? "text-st-published" : s.vs_usual < 1 ? "text-ink-2" : "")}>{pct(s.vs_usual)}</span>
            <span className="ml-1.5 text-ink-2 tnum">{s.posts} posts</span>
          </li>
        );
      })}
    </ul>
  );
}

export function BestTimes() {
  const brand = useBrand();
  const { data, isPending } = useBestTimes(brand.id);
  if (isPending || !data) return <Skeleton className="h-32" />;
  const learning = data.channels.filter((c) => c.status === "learning");
  return (
    <section aria-labelledby="bt-h" className="rounded-card border border-line bg-surface p-5">
      <h2 id="bt-h" className="mb-1 text-base font-semibold">Best times to post</h2>
      <p className="text-sm text-ink-2">
        Each channel against its own usual over the last {data.days} days, in {data.timezone} time. A time counts once {data.min_posts} posts went out then. When a post goes out matters much less than what it says, so use this to choose between slots.
      </p>
      {data.channels.length === 0 ? <p className="mt-3 text-sm">Connect a channel to see its times.</p> : (
        <ul className="mt-4 divide-y divide-line border-t border-line">
          {data.channels.map((c) => (
            <li key={c.account_id} className="flex flex-col gap-2 py-3 sm:flex-row sm:items-start">
              <span className="flex w-44 shrink-0 items-center gap-2 text-sm">
                <PlatformMark platform={c.platform} size={14} />
                <span className="truncate font-medium">@{c.handle}</span>
              </span>
              <div className="min-w-0 flex-1 space-y-1.5 text-sm">
                {c.status === "learning" ? (
                  <p className="text-ink-2">
                    Still learning: {c.posts} {c.posts === 1 ? "post" : "posts"} with numbers, {c.slots_rated} {c.slots_rated === 1 ? "time" : "times"} with {data.min_posts} posts. Two are needed to compare.
                  </p>
                ) : (
                  <>
                    <Slots summary={c} standsOut={data.stands_out_pct} />
                    {!c.clear && <p className="text-ink-2">No time stands out: these do about the same as the channel's usual.</p>}
                  </>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      {learning.length > 0 && data.brand.status === "ready" && (
        <div className="mt-2 space-y-1.5 rounded-control bg-paper p-3 text-sm">
          <p className="font-medium">Across the brand, for channels still learning</p>
          <Slots summary={data.brand} standsOut={data.stands_out_pct} />
          {!data.brand.clear && <p className="text-ink-2">No time stands out across the brand either.</p>}
        </div>
      )}
    </section>
  );
}
