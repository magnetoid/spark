/** Boosts (sensitive): editors ask, an owner approves by typing the amount. */
import { useQuery } from "@tanstack/react-query";
import type { components } from "@/api/schema";
import { useAction } from "@/features/api4";
import { api, unwrap } from "@/lib/api";

type S = components["schemas"];
export type Boosts = S["BoostsOut"];
export type Boost = S["BoostOut"];

const bp = (brand_id: number) => ({ params: { path: { brand_id } } });
const op = (brand_id: number, boost_id: number) => ({ params: { path: { brand_id, boost_id } } });
const K = (b: number) => [["boosts", b], ["activity", b]];

export const useBoosts = (b: number, enabled = true) => useQuery({ queryKey: ["boosts", b], enabled, queryFn: async () => unwrap(await api.GET("/brands/{brand_id}/boosts", bp(b))) });
export const useSaveBoostSettings = (b: number) => useAction(async (body: S["BoostSettingsIn"]) =>
  unwrap(await api.PUT("/brands/{brand_id}/boosts/settings", { ...bp(b), body })), K(b), "Boost settings saved");
export const useAskBoost = (b: number) => useAction(async (body: S["BoostIn"]) =>
  unwrap(await api.POST("/brands/{brand_id}/boosts", { ...bp(b), body })), K(b), "Boost requested. An owner approves it before anything is spent.");
export const useApproveBoost = (b: number) => useAction(async ({ id, amount }: { id: number; amount: number }) =>
  unwrap(await api.POST("/brands/{brand_id}/boosts/{boost_id}/approve", { ...op(b, id), body: { confirm_amount: amount } })), K(b),
  (r) => (r.status === "running" ? "Boost approved and sent to Zernio" : r.status === "failed" ? "Zernio refused the boost" : "Boost approved; Zernio did not confirm it yet"));
export const useRejectBoost = (b: number) => useAction(async (id: number) =>
  unwrap(await api.POST("/brands/{brand_id}/boosts/{boost_id}/reject", op(b, id))), K(b), "Boost rejected");
export const useStopBoost = (b: number) => useAction(async (id: number) =>
  unwrap(await api.POST("/brands/{brand_id}/boosts/{boost_id}/stop", op(b, id))), K(b), "Boost stopped");

export const STATUS_LABEL: Record<string, string> = { requested: "Waiting for approval", approved: "Approved", running: "Running", ended: "Ended", rejected: "Rejected", failed: "Failed" };
export const GOAL_LABEL: Record<string, string> = { engagement: "Engagement", awareness: "Awareness", video_views: "Video views" };

/** "us, de\nFR" → ["US", "DE", "FR"]; anything that isn't two letters is dropped. */
export const countriesIn = (v: string) => [...new Set(v.split(/[\s,]+/).map((s) => s.trim().toUpperCase()).filter((s) => /^[A-Z]{2}$/.test(s)))];
