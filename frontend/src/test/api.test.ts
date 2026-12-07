import { api, ApiError, qs, session } from "../lib/api";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

beforeEach(() => { localStorage.clear(); session.clear(); vi.restoreAllMocks(); });

describe("api client", () => {
  it("builds query strings and skips empty values", () => {
    expect(qs({ a: "1", b: "", c: undefined, d: false })).toBe("?a=1&d=false");
  });
  it("sends bearer, workspace and idempotency headers", async () => {
    session.setTokens({ access_token: "AT", refresh_token: "RT" }); session.setWorkspace("ws-1");
    const f = vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ ok: true }));
    await api("/transactions", { method: "POST", body: { amount: "1.00" }, idempotencyKey: "k1" });
    const [url, init] = f.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/v1/transactions");
    const h = init.headers as Record<string, string>;
    expect(h.Authorization).toBe("Bearer AT"); expect(h["X-Workspace-Id"]).toBe("ws-1"); expect(h["Idempotency-Key"]).toBe("k1");
    expect(init.body).toBe('{"amount":"1.00"}');
  });
  it("maps API errors including field errors", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ error: { code: "validation_error", message: "bad", details: [{ field: "body.amount", message: "too many decimals" }], request_id: "r1" } }, 422));
    const e = await api("/x", { noAuth: true }).catch((x) => x) as ApiError;
    expect(e).toBeInstanceOf(ApiError); expect(e.status).toBe(422); expect(e.fieldErrors).toEqual({ amount: "too many decimals" }); expect(e.requestId).toBe("r1");
  });
  it("refreshes an expired access token once and retries", async () => {
    session.setTokens({ access_token: "old", refresh_token: "RT" });
    const f = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(json({ error: { code: "unauthorized", message: "expired" } }, 401))
      .mockResolvedValueOnce(json({ access_token: "new", refresh_token: "RT2", token_type: "bearer", expires_in: 1800, user: {} }))
      .mockResolvedValueOnce(json({ hello: "world" }));
    expect(await api("/accounts")).toEqual({ hello: "world" });
    expect(f).toHaveBeenCalledTimes(3);
    expect(session.refreshToken).toBe("RT2");
    expect(((f.mock.calls[2][1] as RequestInit).headers as Record<string, string>).Authorization).toBe("Bearer new");
  });
  it("reports network failures clearly", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("fail"));
    await expect(api("/x", { noAuth: true })).rejects.toMatchObject({ code: "network_error" });
  });
});
