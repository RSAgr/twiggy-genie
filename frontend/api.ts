export type Profile = {
  city: string;
  diet: string;
  allergens: string[];
  budget: number | null;
  address: string;
  lat: number | null;
  lng: number | null;
};
export type Dish = {
  id: string;
  name: string;
  restaurant: string;
  price: number;
  quantity: number;
  eta_minutes: number;
  allergens: string[];
  veg_type: string;
  spice_level: number;
  rating: number;
  reasons: string[];
};
export type Cart = {
  items: Dish[];
  restaurant: string;
  total: number;
  address: string;
  eta_minutes: number;
};
export type Order = Cart & { order_id: string; status: string };
export type Restaurant = {
  id: string;
  name: string;
  cuisine: string;
  rating: number;
  current?: boolean;
};
export type Reply = {
  action: string;
  message: string;
  options?: Dish[];
  restaurants?: Restaurant[];
  switching?: boolean;
  steps?: string[];
  model?: string;
  reasons?: string[];
  timings?: { name: string; ms: number; ok: boolean }[];
  mode?: string;
  retrieval?: string;
};
type Event =
  | { event: "tool" | "finished"; name: string }
  | { event: "reply"; data: Reply };
export const diets: Record<string, string> = {
  veg: "Vegetarian",
  jain: "Jain",
  nonveg: "Non-vegetarian",
  eggetarian: "Eggetarian",
};
export const cities = [
  "Bengaluru",
  "Chennai",
  "Delhi",
  "Hyderabad",
  "Mumbai",
  "Pune",
];
export const allergens = [
  "peanut",
  "tree_nut",
  "dairy",
  "egg",
  "shellfish",
  "soy",
  "gluten",
];

export function save(token: string, user = false) {
  localStorage.setItem("twiggyToken", token);
  if (user) localStorage.setItem("twiggyUser", "1");
  else localStorage.removeItem("twiggyUser");
}

const origin = import.meta.env.VITE_API_ORIGIN || "";

// Only probe readiness. Never replay a chat turn, checkout or other write.
export async function waitForServer() {
  if (!origin) return;
  const deadline = Date.now() + 90000;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(origin + "/health", {
        cache: "no-store",
        signal: AbortSignal.timeout(15000),
      });
      if (res.ok && (await res.json()).ok === true) return;
    } catch {
      // A cold gateway can return HTML, time out or omit CORS headers.
    }
    await new Promise((resolve) => setTimeout(resolve, 2500));
  }
  throw new Error("The menu server is taking longer than usual.");
}

async function request(
  path: string,
  body?: unknown,
  method = body ? "POST" : "GET",
  stream = false,
  signal?: AbortSignal,
) {
  const headers = {
    Authorization: "Bearer " + localStorage.getItem("twiggyToken"),
    "Content-Type": "application/json",
    Accept: stream ? "text/event-stream" : "application/json",
  };
  const res = await fetch(origin + "/api/" + path, {
    headers,
    signal,
    method,
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const error = (await res.json().catch(() => ({}))).detail;
    throw Object.assign(
      new Error(
        typeof error === "string"
          ? error
          : error?.[0]?.msg || "Please try again.",
      ),
      { status: res.status },
    );
  }
  return res;
}
export async function api<T>(
  path: string,
  body?: unknown,
  method?: string,
): Promise<T> {
  return (await request(path, body, method)).json();
}
export async function* events<T>(
  path: string,
  body?: unknown,
  signal?: AbortSignal,
) {
  const res = await request(path, body, undefined, true, signal);
  const reader = res.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      const parts = (buffer + value).replaceAll("\r\n", "\n").split("\n\n");
      buffer = parts.pop()!;
      for (const frame of parts) {
        if (frame.startsWith("data:")) yield JSON.parse(frame.slice(5)) as T;
      }
    }
  } finally {
    await reader.cancel();
  }
}
export async function chat(text: string, activity: (name: string) => void) {
  let response: Reply | undefined;
  for await (const e of events<Event>("chat", { text })) {
    if (e.event === "reply") response = e.data;
    if (e.event === "tool") activity(e.name.replaceAll("_", " "));
  }
  if (!response)
    throw new Error(
      "Connection interrupted. Check your bag and recent orders before retrying.",
    );
  return response;
}
