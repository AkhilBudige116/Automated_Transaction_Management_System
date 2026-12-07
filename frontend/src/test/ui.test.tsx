import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { ToastProvider } from "../components/ui";
import * as authMod from "../lib/auth";
import { LoginPage, RegisterPage } from "../pages/AuthPages";
import Upload from "../pages/Upload";
import ImportExport from "../pages/ImportExport";
import { DuplicateList } from "../components/Duplicates";

const wrap = (ui: ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter><ToastProvider>{ui}</ToastProvider></MemoryRouter></QueryClientProvider>);
const auth = (over: Partial<ReturnType<typeof authMod.useAuth>>) => vi.spyOn(authMod, "useAuth").mockReturnValue({
  ready: true, user: null, memberships: [], membership: { workspace_id: "w", workspace_name: "W", role: "viewer", can_export: false, base_currency: "INR", timezone: "Asia/Kolkata" },
  role: "viewer", isOwner: false, canWrite: false, canExport: false, login: vi.fn(), adopt: vi.fn(), logout: vi.fn(), switchWorkspace: vi.fn(), ...over } as never);
const json = (b: unknown, s = 200) => new Response(JSON.stringify(b), { status: s, headers: { "content-type": "application/json" } });

afterEach(() => vi.restoreAllMocks());

describe("login", () => {
  it("shows a clear error for wrong credentials and never reveals which field", async () => {
    const login = vi.fn().mockRejectedValue(new (await import("../lib/api")).ApiError(401, "unauthorized", "Invalid"));
    auth({ login });
    vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ registration_open: false }));
    wrap(<LoginPage />);
    await userEvent.type(screen.getByLabelText("Email"), "a@b.co"); await userEvent.type(screen.getByLabelText("Password"), "wrong-password1");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Incorrect email or password.")).toBeInTheDocument();
    expect(login).toHaveBeenCalledWith("a@b.co", "wrong-password1");
  });

  it("offers first-time signup with password confirmation", async () => {
    auth({}); vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ registration_open: true }));
    wrap(<RegisterPage />);
    expect(screen.getByRole("heading", { name: /create your ledgerly account/i })).toBeInTheDocument();
    expect(screen.getByLabelText("Your name")).toBeInTheDocument();
    expect(screen.getByLabelText("Confirm password")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /back to sign in/i })).toHaveAttribute("href", "/login");
  });
});

describe("role gating", () => {
  it("viewers cannot upload", () => {
    auth({}); vi.spyOn(globalThis, "fetch").mockResolvedValue(json({}));
    wrap(<Upload />);
    expect(screen.getByText(/read-only/i)).toBeInTheDocument();
    expect(screen.queryByTestId("file-input")).toBeNull();
  });
  it("viewers without export permission see no export buttons", async () => {
    auth({ canExport: false }); vi.spyOn(globalThis, "fetch").mockResolvedValue(json([]));
    wrap(<ImportExport />);
    await userEvent.click(screen.getByRole("tab", { name: "Export" }));
    expect(screen.getByText(/do not have export permission/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /download/i })).toBeNull();
  });
  it("editors can pick upload files", async () => {
    auth({ canWrite: true, role: "editor" });
    vi.spyOn(globalThis, "fetch").mockImplementation(async (u) => String(u).includes("/accounts") ? json([{ id: "a1", name: "Main", currency: "INR" }]) : json({ allowed_extensions: [".png"], max_upload_mb: 1, max_pdf_pages: 5, currencies: [], payment_modes: [] }));
    wrap(<Upload />);
    expect(await screen.findByTestId("file-input")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("option", { name: /Main/ })).toBeInTheDocument());
    await userEvent.setup({ applyAccept: false }).upload(screen.getByTestId("file-input"), new File(["x"], "bad.exe"));
    expect(await screen.findByText(/Unsupported type/)).toBeInTheDocument();
  });
});

describe("duplicates", () => {
  it("renders reasons and amounts from strings", () => {
    wrap(<DuplicateList items={[{ transaction_id: "t1", level: "exact", reasons: ["Same reference ID"], score: 1, transaction: { amount: "460.00", currency: "INR", direction: "DEBIT", transaction_date_local: "2026-11-02", account_name: "Main", counterparty: "Shop", reference_id: "R1" } as never }]} />);
    expect(screen.getByText("Same reference ID")).toBeInTheDocument(); expect(screen.getByText("₹460.00")).toBeInTheDocument();
  });
});
