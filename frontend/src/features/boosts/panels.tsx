/** Settings → Boosts. Owners set the ad account and caps and approve each boost by typing its
 *  amount; editors ask for boosts and can stop a running one. */
import { useState, type FormEvent } from "react";
import { useBrand, usePerms } from "@/app/session";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import {
  countriesIn, GOAL_LABEL, STATUS_LABEL, useApproveBoost, useAskBoost, useBoosts, useRejectBoost, useSaveBoostSettings, useStopBoost, type Boost, type Boosts,
} from "@/features/boosts/api";
import { PlatformMark } from "@/lib/platforms";
import { fmtDateTime } from "@/lib/time";
import { cn } from "@/lib/utils";

const fmt = (n: number) => n.toLocaleString(undefined, { maximumFractionDigits: 2 });

export function BoostsTab() {
  const brand = useBrand();
  const { canManage } = usePerms();
  const { data, isPending } = useBoosts(brand.id);
  const [asking, setAsking] = useState(false);
  const [approving, setApproving] = useState<Boost | null>(null);
  if (isPending || !data) return <Skeleton className="h-40" />;
  const on = data.available && data.enabled;
  return (
    <div className="grid gap-6 lg:grid-cols-3">
      <div className="space-y-6 lg:col-span-2">
        <section className="rounded-card border border-line bg-surface" aria-label="Boosts">
          <header className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-3">
            <div><h3 className="font-semibold">Boosts</h3><p className="text-xs text-ink-2">{on ? `${data.settings.currency} ${fmt(data.committed_this_month)} of ${fmt(data.settings.max_per_month)} committed this month.` : "Off: nothing can be boosted."}</p></div>
            {on && data.posts.length > 0 && <Button size="sm" variant="outline" onClick={() => setAsking(true)}>Boost a post</Button>}
          </header>
          {data.boosts.length === 0 ? <p className="px-5 py-4 text-sm text-ink-2">{on ? (data.posts.length ? "No boosts yet. Pick a post that already does well: a boost spreads what works, it rarely rescues what doesn't." : "Publish an Instagram or Facebook post through Zernio first.") : "Boosts you ask for show here."}</p> : (
            <ul className="divide-y divide-line" aria-label="Boost list">
              {data.boosts.map((b) => <BoostRow key={b.id} b={b} canManage={canManage} on={on} onApprove={() => setApproving(b)} />)}
            </ul>
          )}
        </section>
        {canManage && <SettingsCard data={data} />}
      </div>
      <aside className="space-y-2 self-start rounded-card border border-line bg-surface p-4 text-sm text-ink-2">
        <h3 className="font-semibold text-ink">How boosts work</h3>
        <p>Anyone who can post asks for a boost of a published Instagram or Facebook post. Nothing is spent until an owner approves it by typing the amount.</p>
        <p>Each boost has a total budget and an end date, inside the caps below. Zernio checks it with Meta first; the ad account's own payment method pays for it.</p>
        <p>Anyone who can post can stop a running boost. No agent or AI tool can boost.</p>
      </aside>
      {asking && <AskDialog data={data} onClose={() => setAsking(false)} />}
      {approving && <ApproveDialog b={approving} onClose={() => setApproving(null)} />}
    </div>
  );
}

function BoostRow({ b, canManage, on, onApprove }: { b: Boost; canManage: boolean; on: boolean; onApprove: () => void }) {
  const brand = useBrand();
  const reject = useRejectBoost(brand.id);
  const stop = useStopBoost(brand.id);
  return (
    <li className="space-y-1 px-5 py-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <PlatformMark platform={b.platform} size={13} />
        <span className="min-w-0 flex-1 truncate font-medium">{b.post_text || "(post removed)"}<span className="font-normal text-ink-2"> on {b.handle}</span></span>
        <span className={cn("text-xs", b.status === "running" ? "text-st-published" : b.status === "failed" || b.status === "rejected" ? "text-st-failed" : "text-ink-2")}>{STATUS_LABEL[b.status] ?? b.status}</span>
      </div>
      <p className="text-xs text-ink-2">
        {b.currency} {fmt(b.amount)} over {b.days} {b.days === 1 ? "day" : "days"} · {GOAL_LABEL[b.goal] ?? b.goal}{b.countries.length ? ` · ${b.countries.join(", ")}` : ""} · asked by {b.requested_by ?? "someone"}{b.approved_by ? `, approved by ${b.approved_by}` : ""}
      </p>
      {b.spend != null && <p className="text-xs tnum">Spent {b.currency} {fmt(b.spend)}{b.impressions != null ? ` · ${fmt(b.impressions)} impressions` : ""}{b.reach != null ? ` · ${fmt(b.reach)} reached` : ""}{b.clicks != null ? ` · ${fmt(b.clicks)} clicks` : ""}</p>}
      {b.ends_at && b.status === "running" && <p className="text-xs text-ink-2">Ends {fmtDateTime(b.ends_at, brand.timezone)}</p>}
      {b.error && <p className="text-xs text-st-failed">{b.error}</p>}
      {(b.status === "requested" || b.status === "running") && (
        <div className="flex gap-2 pt-1">
          {b.status === "requested" && canManage && <><Button size="sm" disabled={!on} onClick={onApprove}>Approve…</Button><Button size="sm" variant="ghost" onClick={() => reject.mutate(b.id)}>Reject</Button></>}
          {b.status === "running" && <Button size="sm" variant="outline" disabled={stop.isPending} onClick={() => confirm("Stop this boost? It ends on the network now and does not restart.") && stop.mutate(b.id)}>Stop</Button>}
        </div>
      )}
    </li>
  );
}

function AskDialog({ data, onClose }: { data: Boosts; onClose: () => void }) {
  const brand = useBrand();
  const ask = useAskBoost(brand.id);
  const cur = data.settings.currency;
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    e.stopPropagation();
    const fd = new FormData(e.currentTarget);
    ask.mutate({ target_id: Number(fd.get("target_id")), amount: Number(fd.get("amount")), days: Number(fd.get("days")), goal: String(fd.get("goal") || "engagement") as "engagement" | "awareness" | "video_views", countries: countriesIn(String(fd.get("countries") ?? "")) }, { onSuccess: onClose });
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader><DialogTitle>Boost a post</DialogTitle></DialogHeader>
        <form className="space-y-4 text-sm" onSubmit={submit}>
          <div className="space-y-1.5"><Label htmlFor="bo-post">Post</Label><Select name="target_id" defaultValue={String(data.posts[0]?.target_id)}><SelectTrigger id="bo-post"><SelectValue /></SelectTrigger><SelectContent>{data.posts.map((p) => <SelectItem key={p.target_id} value={String(p.target_id)}>{p.handle}: {p.text.slice(0, 60)}</SelectItem>)}</SelectContent></Select></div>
          <div className="grid gap-3 sm:grid-cols-3">
            <div className="space-y-1.5"><Label htmlFor="bo-amount">Total budget ({cur})</Label><Input id="bo-amount" name="amount" type="number" min={1} max={data.settings.max_per_boost} required defaultValue={Math.min(20, data.settings.max_per_boost)} /></div>
            <div className="space-y-1.5"><Label htmlFor="bo-days">Days</Label><Input id="bo-days" name="days" type="number" min={1} max={30} required defaultValue={7} /></div>
            <div className="space-y-1.5"><Label htmlFor="bo-goal">Goal</Label><Select name="goal" defaultValue="engagement"><SelectTrigger id="bo-goal"><SelectValue /></SelectTrigger><SelectContent>{Object.entries(GOAL_LABEL).map(([k, l]) => <SelectItem key={k} value={k}>{l}</SelectItem>)}</SelectContent></Select></div>
          </div>
          <div className="space-y-1.5"><Label htmlFor="bo-countries">Countries (two-letter codes, optional)</Label><Input id="bo-countries" name="countries" placeholder="US, CA" /></div>
          <p className="text-xs text-ink-2">At most {cur} {fmt(data.settings.max_per_boost)} a boost; {cur} {fmt(Math.max(0, data.settings.max_per_month - data.committed_this_month))} left this month. An owner approves it before anything is spent.</p>
          <DialogFooter><Button type="button" variant="ghost" onClick={onClose}>Cancel</Button><Button type="submit" disabled={ask.isPending}>Ask for approval</Button></DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function ApproveDialog({ b, onClose }: { b: Boost; onClose: () => void }) {
  const brand = useBrand();
  const approve = useApproveBoost(brand.id);
  const [typed, setTyped] = useState("");
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    e.stopPropagation();
    approve.mutate({ id: b.id, amount: Number(typed) }, { onSuccess: onClose });
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader><DialogTitle>Approve this boost</DialogTitle></DialogHeader>
        <form className="space-y-4 text-sm" onSubmit={submit}>
          <p>“{b.post_text}” on {b.handle}: <strong>{b.currency} {fmt(b.amount)}</strong> over {b.days} {b.days === 1 ? "day" : "days"}. Zernio checks it with Meta first, then the ad account is charged as it runs.</p>
          <div className="space-y-1.5"><Label htmlFor="bo-confirm">Type {fmt(b.amount)} to approve</Label><Input id="bo-confirm" inputMode="numeric" autoComplete="off" autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} /></div>
          <DialogFooter><Button type="button" variant="ghost" onClick={onClose}>Cancel</Button><Button type="submit" disabled={approve.isPending || Number(typed) !== b.amount}>Approve and spend {b.currency} {fmt(b.amount)}</Button></DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function SettingsCard({ data }: { data: Boosts }) {
  const brand = useBrand();
  const save = useSaveBoostSettings(brand.id);
  const [enabled, setEnabled] = useState(data.enabled);
  const s = data.settings;
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    save.mutate({ enabled, ad_account_id: String(fd.get("ad_account_id") || "").trim() || null, currency: String(fd.get("currency") || "USD").trim().toUpperCase(), max_per_boost: Number(fd.get("max_per_boost")), max_per_month: Number(fd.get("max_per_month")) });
  };
  return (
    <section className="rounded-card border border-line bg-surface p-5" aria-label="Boost settings">
      <form className="space-y-4 text-sm" onSubmit={submit}>
        <div className="flex items-start justify-between gap-3">
          <div><h3 className="font-semibold">Settings</h3><p className="text-xs text-ink-2">{data.available ? "Only owners change these. Every change goes to the activity log." : "This Spark install does not allow boosts (Settings → Connectors → Sensitive features)."}</p></div>
          <label className="flex items-center gap-2"><Switch checked={enabled} disabled={!data.available} onCheckedChange={setEnabled} aria-label={`Boosts for ${brand.name}`} />{enabled ? "On" : "Off"}</label>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1.5"><Label htmlFor="bs-account">Meta ad account ID</Label><Input id="bs-account" name="ad_account_id" placeholder="act_1234567890" defaultValue={s.ad_account_id ?? ""} /></div>
          <div className="space-y-1.5"><Label htmlFor="bs-currency">Currency</Label><Input id="bs-currency" name="currency" maxLength={3} required pattern="[A-Za-z]{3}" defaultValue={s.currency} /></div>
          <div className="space-y-1.5"><Label htmlFor="bs-boost">Most for one boost</Label><Input id="bs-boost" name="max_per_boost" type="number" min={0} required defaultValue={s.max_per_boost} /></div>
          <div className="space-y-1.5"><Label htmlFor="bs-month">Most in a month</Label><Input id="bs-month" name="max_per_month" type="number" min={0} required defaultValue={s.max_per_month} /></div>
        </div>
        <Button type="submit" disabled={save.isPending || (!data.available && enabled)}>Save</Button>
      </form>
    </section>
  );
}
