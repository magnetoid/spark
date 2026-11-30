/** Add the person behind a comment or message to contacts, as a lead from that post. */
import { useState, type FormEvent } from "react";
import { Loader2, UserPlus } from "lucide-react";
import type { components } from "@/api/schema";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useAddLead } from "@/features/inbox/api";

type Item = components["schemas"]["InboxItemOut"];

const EMAIL = /[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/i;

/** The first email address someone wrote in the thread, if any. */
export function emailIn(texts: string[]): string {
  for (const t of texts) {
    const m = EMAIL.exec(t ?? "");
    if (m) return m[0].toLowerCase();
  }
  return "";
}

export function AddLeadButton({ brandId, item, texts }: { brandId: number; item: Item; texts: string[] }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button size="sm" variant="ghost" onClick={() => setOpen(true)} title="Add to contacts"><UserPlus className="size-4" /><span className="sr-only sm:not-sr-only">Add to contacts</span></Button>
      {open && <AddLeadDialog brandId={brandId} item={item} texts={texts} onClose={() => setOpen(false)} />}
    </>
  );
}

function AddLeadDialog({ brandId, item, texts, onClose }: { brandId: number; item: Item; texts: string[]; onClose: () => void }) {
  const add = useAddLead(brandId);
  const [first, ...rest] = (item.author.name || "").split(" ");
  const [email, setEmail] = useState(emailIn(texts));
  const [firstName, setFirst] = useState(first ?? "");
  const [lastName, setLast] = useState(rest.join(" "));
  const submit = (e: FormEvent) => {
    e.preventDefault();
    e.stopPropagation();
    add.mutate({ id: item.id, body: { email: email.trim(), first_name: firstName.trim() || null, last_name: lastName.trim() || null, list_ids: [] } }, {
      onSuccess: () => onClose(),
    });
  };
  const from = item.kind === "comment" && item.post?.content ? "this comment's post" : "this conversation";
  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Add {item.author.name || "this person"} to contacts</DialogTitle>
          <DialogDescription>They are counted as a lead from {from}. Networks don't share email addresses, so ask for one first.</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-3">
          <div className="space-y-1.5"><Label htmlFor="lead-email">Email</Label><Input id="lead-email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@example.com" autoFocus /></div>
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1.5"><Label htmlFor="lead-first">First name</Label><Input id="lead-first" value={firstName} onChange={(e) => setFirst(e.target.value)} /></div>
            <div className="space-y-1.5"><Label htmlFor="lead-last">Last name</Label><Input id="lead-last" value={lastName} onChange={(e) => setLast(e.target.value)} /></div>
          </div>
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={add.isPending || !email.trim()}>{add.isPending ? <Loader2 className="size-4 animate-spin" /> : <UserPlus className="size-4" />}Add to contacts</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
