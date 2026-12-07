// Money is handled exclusively as decimal strings. Never parseFloat() an amount.
const SYMBOL: Record<string, string> = { INR: "₹", USD: "$", EUR: "€", GBP: "£", AED: "AED ", SGD: "S$" };

function group(int: string, currency: string): string {
  if (currency === "INR" && int.length > 3) {
    const last3 = int.slice(-3);
    const rest = int.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ",");
    return `${rest},${last3}`;
  }
  return int.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
}

export function money(v: string | null | undefined, currency = "INR", opts: { sign?: boolean } = {}): string {
  if (v === null || v === undefined || v === "") return "—";
  const neg = v.startsWith("-");
  const [i, f = "00"] = v.replace(/^[-+]/, "").split(".");
  const body = `${SYMBOL[currency] ?? `${currency} `}${group(i || "0", currency)}.${(f + "00").slice(0, 2)}`;
  return neg ? `−${body}` : opts.sign ? `+${body}` : body;
}

/** Normalise a user-typed amount ("1,200.5", "₹ 460") into a canonical decimal string, or null if invalid. */
export function parseAmount(input: string): string | null {
  const s = input.replace(/[₹$€£,\s]/g, "");
  if (!/^\d+(\.\d{1,2})?$/.test(s)) return null;
  const [i, f = ""] = s.split(".");
  const intPart = i.replace(/^0+(?=\d)/, "");
  return `${intPart}.${(f + "00").slice(0, 2)}`;
}

export const isNegative = (v: string) => v.startsWith("-");
/** Compare two non-negative decimal strings with the same scale. */
export function cmpDec(a: string, b: string): number {
  const [ai, af = ""] = a.split("."); const [bi, bf = ""] = b.split(".");
  const ni = ai.replace(/^0+/, "") , nj = bi.replace(/^0+/, "");
  if (ni.length !== nj.length) return ni.length < nj.length ? -1 : 1;
  if (ni !== nj) return ni < nj ? -1 : 1;
  const L = Math.max(af.length, bf.length);
  const x = af.padEnd(L, "0"), y = bf.padEnd(L, "0");
  return x === y ? 0 : x < y ? -1 : 1;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export function fmtDate(d: string | null | undefined): string {
  if (!d) return "—";
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(d);
  return m ? `${m[3]} ${MONTHS[Number(m[2]) - 1]} ${m[1]}` : d;
}
export function fmtMonth(m: string): string {
  const x = /^(\d{4})-(\d{2})/.exec(m);
  return x ? `${MONTHS[Number(x[2]) - 1]} ${x[1]}` : m;
}
export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return iso;
  return d.toLocaleString("en-IN", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}
export function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1048576).toFixed(1)} MB`;
}
export const today = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
export const thisMonth = () => today().slice(0, 7);
export function monthBounds(m: string): { from: string; to: string } {
  const [y, mo] = m.split("-").map(Number);
  const last = new Date(y, mo, 0).getDate();
  return { from: `${m}-01`, to: `${m}-${String(last).padStart(2, "0")}` };
}
export const titleCase = (s: string) => s.replace(/[_-]/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
