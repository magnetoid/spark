/** Comment messages: a keyword comment on Instagram or Facebook gets one private message back.
 *  Owners only, and only when the install allows it; the brand's own switch stops all of them. */
import { useState, type FormEvent } from "react";
import { Pencil, Trash2 } from "lucide-react";
import { useBrand, usePerms, useSession } from "@/app/session";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import {
  PAUSED_LABEL, SEND_LABEL, SKIP_REASON, useAutomations, useAutomationSwitch, useCreateAutomation, useDeleteAutomation, useUpdateAutomation, type Automation,
} from "@/features/inbox/api";
import { useAccounts } from "@/features/posts/api";
import { PlatformMark } from "@/lib/platforms";
import { fmtDateTime } from "@/lib/time";
import { cn } from "@/lib/utils";

const MATCH = { word: "Has the word", contains: "Contains the text", exact: "Is exactly" } as const;
type Match = keyof typeof MATCH;
export const keywordsIn = (v: string) => v.split(/\r?\n|,/).map((s) => s.trim()).filter(Boolean);

export function CommentMessagesSection() {
  const brand = useBrand();
  const { canManage } = usePerms();
  const { data: session } = useSession();
  const allowed = Boolean(session?.features.comment_dm) && canManage;
  const { data, isPending } = useAutomations(brand.id, allowed);
  const { data: accounts = [] } = useAccounts(brand.id);
  const channels = accounts.filter((a) => a.provider === "zernio" && (a.platform === "instagram" || a.platform === "facebook"));
  const toggle = useAutomationSwitch(brand.id);
  const create = useCreateAutomation(brand.id);
  const update = useUpdateAutomation(brand.id);
  const remove = useDeleteAutomation(brand.id);
  const [editing, setEditing] = useState<Automation | "new" | null>(null);
  if (!allowed) return null;

  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    e.stopPropagation();
    const fd = new FormData(e.currentTarget);
    const body = { name: String(fd.get("name")).trim(), keywords: keywordsIn(String(fd.get("keywords") ?? "")), match_mode: String(fd.get("match_mode") || "word") as Match, message: String(fd.get("message")).trim() };
    if (editing === "new") create.mutate({ ...body, enabled: true, account_id: Number(fd.get("account_id")) }, { onSuccess: () => setEditing(null) });
    else if (editing) update.mutate({ id: editing.id, body }, { onSuccess: () => setEditing(null) });
  };
  const on = data?.enabled ?? false;
  const tz = brand.timezone;
  return (
    <section className="rounded-card border border-line bg-surface" aria-label="Comment messages">
      <header className="flex flex-wrap items-start justify-between gap-3 border-b border-line px-5 py-3">
        <div className="max-w-prose">
          <h3 className="font-semibold">Comment messages</h3>
          <p className="text-xs text-ink-2">When someone comments a keyword on Instagram or Facebook, they get one private message from {brand.name}. Meta allows one per comment, within 7 days of it.</p>
        </div>
        {data && <label className="flex items-center gap-2 text-sm"><Switch checked={on} disabled={toggle.isPending} onCheckedChange={(v) => toggle.mutate(v)} aria-label={`Comment messages for ${brand.name}`} />{on ? "On" : "Off"}</label>}
      </header>
      {isPending || !data ? <Skeleton className="m-5 h-16" /> : (
        <>
          <p className="border-b border-line px-5 py-2 text-xs text-ink-2">
            {on ? `Limits: one message per comment, one per person a day, at most ${data.daily_cap} per channel a day. Turning this off stops every automation at once.` : "Off: nothing is sent. Turn it on to set up automations."}
          </p>
          {data.automations.length === 0 ? <p className="px-5 py-4 text-sm text-ink-2">{channels.length ? "None yet. A good first one: comments with “guide” get the link to your free guide." : "Connect an Instagram or Facebook channel through Zernio first."}</p> : (
            <ul className="divide-y divide-line">
              {data.automations.map((a) => (
                <li key={a.id} className="flex items-center gap-3 px-5 py-3 text-sm">
                  <Switch checked={a.enabled} disabled={!on && !a.enabled} onCheckedChange={(v) => update.mutate({ id: a.id, body: { enabled: v } })} aria-label={`${a.name} on`} />
                  <div className="min-w-0 flex-1">
                    <div className={cn("flex items-center gap-1.5 font-medium", !a.enabled && "text-ink-2")}><PlatformMark platform={a.platform} size={13} />{a.name}<span className="font-normal text-ink-2">on {a.handle}</span></div>
                    <p className="truncate text-xs text-ink-2">{MATCH[a.match_mode as Match] ?? MATCH.word} {a.keywords.map((k) => `“${k}”`).join(" or ")} → {a.message}</p>
                    {a.paused_reason && <p className="text-xs text-st-failed">{PAUSED_LABEL[a.paused_reason] ?? "Paused"}. Turn it back on when you are ready.</p>}
                  </div>
                  <span className="text-right text-xs text-ink-2 tnum">{a.sent_today} today<span className="block">{a.sent_total} in all</span></span>
                  <span className="flex gap-0.5"><Button size="icon" variant="ghost" aria-label={`Edit ${a.name}`} disabled={!on} onClick={() => setEditing(a)}><Pencil className="size-4" /></Button><Button size="icon" variant="ghost" aria-label={`Remove ${a.name}`} onClick={() => confirm(`Remove “${a.name}”? Messages already sent stay in the log.`) && remove.mutate(a.id)}><Trash2 className="size-4" /></Button></span>
                </li>
              ))}
            </ul>
          )}
          {on && channels.length > 0 && <div className="border-t border-line px-5 py-3"><Button size="sm" variant="outline" onClick={() => setEditing("new")}>Add an automation</Button></div>}
          {data.recent.length > 0 && (
            <div className="border-t border-line px-5 py-3">
              <h4 className="mb-2 text-xs font-medium text-ink-2">Latest</h4>
              <ul className="space-y-1.5 text-sm" aria-label="Latest comment messages">
                {data.recent.slice(0, 10).map((s) => (
                  <li key={s.id} className="flex items-baseline gap-2">
                    <span className={cn("w-20 shrink-0 text-xs", s.status === "sent" ? "text-st-published" : s.status === "skipped" ? "text-ink-2" : "text-st-failed")}>{SEND_LABEL[s.status] ?? s.status}</span>
                    <span className="min-w-0 flex-1 truncate"><span className="font-medium">{s.author}</span> <span className="text-ink-2">“{s.comment}”{s.status === "skipped" && s.reason ? `, ${SKIP_REASON[s.reason] ?? s.reason}` : ""}</span></span>
                    <span className="shrink-0 text-xs text-ink-2">{fmtDateTime(s.created_at, tz)}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
      <Dialog open={editing !== null} onOpenChange={(o) => !o && setEditing(null)}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader><DialogTitle>{editing === "new" ? "New comment message" : "Edit comment message"}</DialogTitle></DialogHeader>
          <form key={editing === "new" ? "new" : editing?.id} className="space-y-4 text-sm" onSubmit={submit}>
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="space-y-1.5"><Label htmlFor="cm-name">Name</Label><Input id="cm-name" name="name" required maxLength={120} autoFocus defaultValue={editing !== "new" ? editing?.name : ""} placeholder="Free guide" /></div>
              {editing === "new" ? (
                <div className="space-y-1.5"><Label htmlFor="cm-channel">Channel</Label><Select name="account_id" defaultValue={channels[0] ? String(channels[0].id) : undefined}><SelectTrigger id="cm-channel"><SelectValue /></SelectTrigger><SelectContent>{channels.map((c) => <SelectItem key={c.id} value={String(c.id)}>{c.handle}</SelectItem>)}</SelectContent></Select></div>
              ) : <div className="space-y-1.5"><span className="text-xs text-ink-2">Channel</span><p className="py-2">{editing?.handle}</p></div>}
            </div>
            <div className="grid gap-3 sm:grid-cols-[10rem_1fr]">
              <div className="space-y-1.5"><Label htmlFor="cm-match">When a comment</Label><Select name="match_mode" defaultValue={editing !== "new" ? editing?.match_mode : "word"}><SelectTrigger id="cm-match"><SelectValue /></SelectTrigger><SelectContent>{Object.entries(MATCH).map(([k, l]) => <SelectItem key={k} value={k}>{l}</SelectItem>)}</SelectContent></Select></div>
              <div className="space-y-1.5"><Label htmlFor="cm-kw">Keywords (comma separated)</Label><Input id="cm-kw" name="keywords" required defaultValue={editing !== "new" ? editing?.keywords.join(", ") : ""} placeholder="guide, send it" /></div>
            </div>
            <div className="space-y-1.5"><Label htmlFor="cm-msg">Message</Label><Textarea id="cm-msg" name="message" required maxLength={1000} rows={4} defaultValue={editing !== "new" ? editing?.message : ""} placeholder="Hi {name}! Here is the guide: https://…" />
              <p className="text-xs text-ink-2">{"{name}"} becomes their first name.{brand.auto_shorten_links ? " Links become tracked short links." : ""} It is checked against the brand's guardrails.</p></div>
            <DialogFooter><Button type="button" variant="ghost" onClick={() => setEditing(null)}>Cancel</Button><Button type="submit" disabled={create.isPending || update.isPending}>{editing === "new" ? "Add automation" : "Save"}</Button></DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </section>
  );
}
