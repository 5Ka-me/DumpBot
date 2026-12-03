/** The dev mock API keeps the backend's rules where screens depend on them. */
import { describe, expect, it } from "vitest";
import { MockApi } from "./api.ts";

const AUTH = "tma test";

describe("PATCH /api/items/{id} period", () => {
  it("turns a deadline item into that span, like the backend", () => {
    const api = new MockApi();
    const deadline = api.db.get(21)!; // «Сдать отчёт», role deadline
    expect(deadline.role).toBe("deadline");

    const answer = api.handle({ method: "PATCH", path: "/api/items/21", body: { period: "next_week" }, query: new URLSearchParams(), authorization: AUTH });

    expect(answer.status).toBe(200);
    const { item } = answer.json as { item: { role: string; period: { kind: string } | null; occurrence: { precision: string } | null } };
    expect(item.role).toBe("event");
    expect(item.period?.kind).toBe("week");
    expect(item.occurrence?.precision).toBe("period");
  });
});

describe("the item's time is its notification time (2026-10-07)", () => {
  const NOW = Date.parse("2026-10-06T08:00:00Z"); // Tue 10:00 in Warsaw
  const call = (api: MockApi, method: string, path: string, body?: unknown, now = NOW) =>
    api.handle({ method, path, body, query: new URLSearchParams(), authorization: AUTH }, now);
  type Detail = { item: { when_text: string; occurrence: { due_local: string }; reminders: { fire_at: string }[] }; message: string };

  it("snooze moves the time and leaves one notification there, never earlier", () => {
    const api = new MockApi(NOW);
    // "Позвонить в банк" at 15:00, snoozed an hour at 10:00: one more reminder at 11:00, still 15:00
    const early = call(api, "POST", "/api/items/1/snooze", { minutes: 60 }).json as Detail;
    expect(early.message).toBe("⏰ Напомню сегодня 11:00");
    expect(early.item.occurrence.due_local).toBe("2026-10-06T15:00");
    expect(early.item.when_text).toBe("🔔 сегодня 11:00 и 15:00");

    const due = NOW + 5 * 3_600_000 + 5 * 60_000; // 15:05: the time has come
    const answer = call(api, "POST", "/api/items/1/snooze", { minutes: 60 }, due).json as Detail;
    expect(answer.message).toBe("⏰ Напомню сегодня 16:05");
    expect(answer.item.occurrence.due_local).toBe("2026-10-06T16:05");
    expect(answer.item.reminders.map((r) => r.fire_at)).toEqual(["2026-10-06T14:05:00Z"]);
    expect(answer.item.when_text).toBe("🔔 сегодня 16:05");
    const today = call(api, "GET", "/api/today", undefined, due).json as { open: { id: number; due_at: string }[] };
    expect(today.open.find((r) => r.id === 1)?.due_at).toBe("2026-10-06T14:05:00Z");

    const tomorrow = call(api, "POST", "/api/items/1/snooze", { tomorrow: true }, due).json as Detail;
    expect(tomorrow.item.occurrence.due_local).toBe("2026-10-07T16:05");
  });

  it("lists several notification times and has no «напомнить за»", () => {
    const api = new MockApi(NOW);
    const detail = call(api, "GET", "/api/items/2").json as Record<string, unknown> & Detail["item"];
    expect(detail.when_text).toBe("🔔 завтра 09:30 и 10:15");
    expect("lead_minutes" in detail).toBe(false);
    const refused = call(api, "PATCH", "/api/items/2", { lead: [30] });
    expect(refused.status).toBe(400);
    const { prefs } = call(api, "PATCH", "/api/settings", { lead_minutes: 15, soon_days: 3 }).json as { prefs: Record<string, unknown> };
    expect(prefs.soon_days).toBe(3);
    expect("lead_minutes" in prefs).toBe(false);
  });
});

describe("one reminder kind (task / event / purchase merged)", () => {
  const call = (api: MockApi, method: string, path: string, body?: unknown, query = new URLSearchParams()) =>
    api.handle({ method, path, body, query, authorization: AUTH });

  it("offers the reminder first and the dump kinds after it", () => {
    const me = call(new MockApi(), "GET", "/api/me").json as { kinds: { kind: string; label: string; emoji: string }[] };
    expect(me.kinds.map((k) => k.kind)).toEqual(["reminder", "idea", "note", "link", "meme", "quote", "other"]);
    expect(me.kinds[0]).toEqual({ kind: "reminder", label: "Напоминание", emoji: "📌" });
  });

  it("takes an old kind name as a reminder, in a patch and in the feed filter", () => {
    const api = new MockApi();
    const patched = call(api, "PATCH", "/api/items/1", { kind: "idea" });
    expect(patched.status).toBe(200);
    const back = call(api, "PATCH", "/api/items/1", { kind: "purchase" }).json as { item: { kind: string } };
    expect(back.item.kind).toBe("reminder");
    expect(call(api, "PATCH", "/api/items/1", { kind: "chore" }).status).toBe(400);

    const legacy = call(api, "GET", "/api/feed", undefined, new URLSearchParams({ kinds: "event", limit: "100" })).json as { rows: { kind: string }[] };
    const plain = call(api, "GET", "/api/feed", undefined, new URLSearchParams({ kinds: "reminder", limit: "100" })).json as { rows: { kind: string }[] };
    expect(legacy.rows.length).toBeGreaterThan(0);
    expect(legacy.rows).toEqual(plain.rows);
  });

  it("splits only a reminder", () => {
    const api = new MockApi();
    call(api, "PATCH", "/api/items/1", { kind: "note" });
    const refused = call(api, "POST", "/api/items/1/split", {});
    expect(refused.status).toBe(409);
    call(api, "PATCH", "/api/items/1", { kind: "reminder" });
    expect(call(api, "POST", "/api/items/1/split", {}).status).toBe(202);
  });
});
