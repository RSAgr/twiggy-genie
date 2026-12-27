import { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  ShoppingBag,
  MapPin,
  ArrowUp,
  Star,
  Flame,
  Leaf,
  Soup,
  Clock3,
  BadgeCheck,
  ChevronDown,
} from "lucide-react";
import {
  api,
  chat,
  save,
  waitForServer,
  events,
  diets,
  cities,
  allergens,
  type Cart,
  type Order,
  type Profile,
  type Restaurant,
  type Reply,
} from "./api";
import bowl from "./bowl.svg";
import "./style.css";

const label = (s: string) => s.replaceAll("_", " ");
const errorText = (e: unknown) =>
  e instanceof Error ? e.message : "Please try again.";
const message = (text: string): Reply => ({ action: "note", message: text });
const signedIn = () => !!localStorage.getItem("twiggyUser");

function Settings({
  profile,
  account,
  close,
  updated,
}: {
  profile: Profile;
  account: boolean;
  close: () => void;
  updated: (profile: Profile) => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    ref.current?.showModal();
  }, []);
  return (
    <dialog ref={ref} onCancel={close} aria-labelledby="form-title">
      <form
        id="profileForm"
        onSubmit={async (e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          setSaving(true);
          try {
            if (account) {
              const action =
                ((e.nativeEvent as SubmitEvent).submitter as HTMLButtonElement)
                  ?.value || "login";
              const result = await api<{ token: string }>(action, {
                username: f.get("username"),
                password: f.get("password"),
                ...(action === "signup" ? { profile } : {}),
              });
              save(result.token, true);
              location.reload();
              return;
            }
            const num = (k: string) => (f.get(k) ? Number(f.get(k)) : null);
            const data = await api<Profile>(
              "profile",
              {
                ...Object.fromEntries(f),
                allergens: f.getAll("allergens"),
                budget: num("budget"),
                lat: num("lat"),
                lng: num("lng"),
              },
              "PUT",
            );
            updated(data);
            close();
          } catch (err) {
            setError(errorText(err));
          } finally {
            setSaving(false);
          }
        }}
      >
        <div className="row">
          <h2 id="form-title">
            {account ? "Save your orders" : "Food preferences"}
          </h2>
          <button type="button" className="link" onClick={close}>
            Close
          </button>
        </div>
        {account ? (
          <>
            <p>Guest orders and bags stay separate.</p>
            <label>
              Username
              <input
                name="username"
                autoComplete="username"
                minLength={3}
                maxLength={80}
                required
              />
            </label>
            <label>
              Password
              <input
                name="password"
                type="password"
                autoComplete="current-password"
                minLength={8}
                maxLength={128}
                required
                placeholder="At least 8 characters"
              />
            </label>
          </>
        ) : (
          <>
            <label>
              Delivery city
              <select name="city" defaultValue={profile.city}>
                {cities.map((c) => (
                  <option key={c}>{c}</option>
                ))}
              </select>
            </label>
            <label>
              Address label
              <input
                name="address"
                defaultValue={profile.address}
                required
                maxLength={180}
              />
            </label>
            <details>
              <summary>Coordinates for delivery estimates</summary>
              <p>Leave both blank for the city centre.</p>
              <div className="row">
                {(["lat", "lng"] as const).map((k) => (
                  <label key={k}>
                    {k === "lat" ? "Latitude" : "Longitude"}
                    <input
                      name={k}
                      type="number"
                      step="any"
                      defaultValue={profile[k] ?? ""}
                    />
                  </label>
                ))}
              </div>
            </details>
            <label>
              Budget per order (₹)
              <input
                name="budget"
                type="number"
                min="1"
                max="100000"
                defaultValue={profile.budget ?? ""}
                placeholder="No limit"
              />
            </label>
            <label>
              Diet
              <select name="diet" defaultValue={profile.diet}>
                {Object.entries(diets).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
            <fieldset>
              <legend>Exclude allergens</legend>
              <div id="allergies">
                {allergens.map((a) => (
                  <label key={a}>
                    <input
                      name="allergens"
                      type="checkbox"
                      value={a}
                      defaultChecked={profile.allergens.includes(a)}
                    />{" "}
                    {label(a)}
                  </label>
                ))}
              </div>
            </fieldset>
          </>
        )}
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        {account ? (
          <div className="row">
            <button className="primary" disabled={saving} value="login">
              Sign in
            </button>
            <button disabled={saving} value="signup">
              Create account
            </button>
          </div>
        ) : (
          <button className="primary" disabled={saving}>
            Save preferences
          </button>
        )}
      </form>
    </dialog>
  );
}

function Response({
  item,
  ask,
  disabled,
}: {
  item: Reply;
  ask: (t: string) => void;
  disabled: boolean;
}) {
  if (item.action === "user") return <div className="user">{item.message}</div>;
  return (
    <div className="bot">
      <strong>✳ Genie</strong>
      {item.message}
      {!!item.reasons?.length && (
        <p className="why">
          <BadgeCheck size={15} /> {item.reasons.join(" · ")}
        </p>
      )}
      {!!item.restaurants?.length && (
        <div className="menuList">
          {item.restaurants.map((r) => (
            <button
              className={r.current ? "choice current" : "choice"}
              key={r.id}
              disabled={disabled}
              onClick={() => ask("Menu " + r.id)}
            >
              <span className="row">
                <b>{r.name}</b>
                <b>★ {r.rating}</b>
              </span>
              <span className="row">
                {r.cuisine}
                <span className="add">
                  {r.current ? "Your bag · Menu →" : "View menu →"}
                </span>
              </span>
            </button>
          ))}
        </div>
      )}
      {!!item.options?.length && (
        <div className="menuList">
          {item.options.map((d, i) => (
            <button
              key={d.id}
              className="choice"
              disabled={disabled}
              onClick={() => ask("option " + (i + 1))}
            >
              <span className="row">
                <b>
                  {d.quantity > 1 ? d.quantity + " × " : ""}
                  {d.name}
                </b>
                <b>₹{d.quantity * d.price}</b>
              </span>
              <span>
                {d.restaurant} · {d.eta_minutes} min · Spice {d.spice_level}/5
              </span>
              <span className="why">{d.reasons.join(" · ")}</span>
              <span>
                Listed allergens · {d.allergens.map(label).join(", ") || "None"}
              </span>
              <span className="add">
                {item.switching ? "Review switch →" : "+ Add to bag"}
              </span>
            </button>
          ))}
        </div>
      )}
      {item.action === "switch" && (
        <div className="switchActions">
          <button disabled={disabled} onClick={() => ask("Keep my bag")}>
            Keep my bag
          </button>
          <button disabled={disabled} onClick={() => ask("Switch restaurant")}>
            Replace bag &amp; switch
          </button>
        </div>
      )}
      {["preview", "reconfirm"].includes(item.action) && (
        <div>
          <button data-ask="yes" disabled={disabled} onClick={() => ask("yes")}>
            {item.action === "preview"
              ? "Yes, place order"
              : "Yes, confirm again"}
          </button>
          <button disabled={disabled} onClick={() => ask("no")}>
            No, keep editing
          </button>
        </div>
      )}
      {!!item.timings?.length && (
        <details>
          <summary>
            {item.timings.length} tool calls · {item.mode}
            {item.retrieval &&
              " · " +
                (item.retrieval === "hybrid"
                  ? "BM25 + Indic-E5"
                  : item.retrieval)}
          </summary>
          {item.steps && (
            <p>
              LangGraph · {item.steps.join(" → ")}
              {item.model && " · " + item.model}
            </p>
          )}
          {item.timings.map((t, i) => (
            <div className="row" key={i}>
              <code>
                {t.ok ? "✓" : "×"} {t.name}
              </code>
              <span>{t.ms} ms</span>
            </div>
          ))}
        </details>
      )}
    </div>
  );
}

function App() {
  const [startupError, setStartupError] = useState("");
  const [profile, setProfile] = useState<Profile>();
  const [cart, setCart] = useState<Cart>();
  const [orders, setOrders] = useState<Order[]>([]);
  const [places, setPlaces] = useState<Restaurant[]>([]);
  const [items, setItems] = useState<Reply[]>([]);
  const [activity, setActivity] = useState("");
  const [dialog, show] = useState<"profile" | "account" | null>(null);
  const [timely, setTimely] = useState([
    "Meal picks",
    "Show me dinner options",
  ]);
  const feed = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const push = (r: Reply) => setItems((old) => [...old, r]);
  const busy = !!activity;
  async function refresh() {
    const [bag, recent] = await Promise.all([
      api<Cart>("cart"),
      api<Order[]>("orders"),
    ]);
    setCart(bag);
    setOrders(recent);
  }
  useEffect(() => {
    async function start() {
      await waitForServer();
      let p: Profile | undefined;
      if (localStorage.getItem("twiggyToken")) {
        try {
          p = await api<Profile>("profile");
        } catch (e) {
          if ((e as { status: number }).status !== 401) throw e;
        }
      }
      if (!p) {
        save(
          (
            await api<{ token: string }>("eval/token", {
              city: "Bengaluru",
              diet: "veg",
            })
          ).token,
        );
        p = await api<Profile>("profile");
      }
      await refresh();
      setProfile(p);
    }
    start().catch((err) => setStartupError(errorText(err)));
  }, []);
  useEffect(() => {
    if (!profile) return;
    let ignore = false;
    const h = Number(
      new Intl.DateTimeFormat("en-GB", {
        hour: "2-digit",
        hourCycle: "h23",
        timeZone: "Asia/Kolkata",
      }).format(new Date()),
    );
    const [title, wish] =
      h >= 5 && h < 11
        ? ["Breakfast picks", "South Indian"]
        : h >= 11 && h < 16
          ? ["Lunch picks", "Healthy"]
          : h >= 16 && h < 19
            ? ["Evening snacks", "Street Food"]
            : h >= 19 && h < 23
              ? ["Dinner picks", "North Indian"]
              : ["Late-night picks", "Healthy"];
    setPlaces([]);
    api<{ restaurants: Restaurant[] }>("search", {})
      .then(({ restaurants }) => {
        if (ignore) return;
        setPlaces(
          restaurants.map(({ id, name, rating, cuisine }) => ({
            id,
            name,
            rating,
            cuisine,
          })),
        );
        const cuisine =
          restaurants.find((r) => r.cuisine === wish)?.cuisine ||
          restaurants[0]?.cuisine;
        if (cuisine) setTimely([title, "Show me " + cuisine + " options"]);
      })
      .catch(() => {});
    return () => {
      ignore = true;
    };
  }, [profile]);
  const active = orders
    .filter((o) => !["CANCELLED", "DELIVERED"].includes(o.status))
    .map((o) => o.order_id)
    .join(",");
  useEffect(() => {
    const ctl = new AbortController();
    async function watch(id: string) {
      try {
        let first = true;
        for await (const order of events<Order>(
          "orders/" + id + "/events",
          undefined,
          ctl.signal,
        )) {
          setOrders((prev) => prev.map((o) => (o.order_id === id ? order : o)));
          if (!first)
            push(
              message(
                order.restaurant + " · " + label(order.status.toLowerCase()),
              ),
            );
          first = false;
        }
      } catch {
        if (!ctl.signal.aborted)
          push(message("Live updates paused. Ask Genie to track your order."));
      }
    }
    if (active) active.split(",").forEach(watch);
    return () => ctl.abort();
  }, [active]);
  useEffect(() => {
    const list = feed.current;
    if (!list) return;
    const last = list.lastElementChild;
    if (!items.length) list.scrollTop = 0;
    else if (!activity && last && last.clientHeight > list.clientHeight * 0.7)
      list.scrollTop +=
        last.getBoundingClientRect().top -
        list.getBoundingClientRect().top -
        12;
    else list.scrollTop = list.scrollHeight;
  }, [items, activity]);
  async function ask(text: string) {
    if (!text.trim() || busy || !profile) return;
    document.getElementById("chat")?.scrollIntoView({ block: "nearest" });
    push({ action: "user", message: text });
    setActivity("Checking your request");
    try {
      push(await chat(text, setActivity));
    } catch (err) {
      push(message(errorText(err)));
    }
    try {
      await refresh();
    } catch (err) {
      push(message(errorText(err)));
    }
    setActivity("");
    input.current?.focus({ preventScroll: true });
  }
  const ideas = [
    [
      Flame,
      "Something spicy",
      "Under ₹300 in 30 min, no peanuts",
      "Something spicy under ₹300 in 30 minutes, no peanuts",
    ],
    [
      Leaf,
      "Keep it veggie",
      "Dairy-free options under ₹350",
      "Show me vegetarian options without dairy under ₹350",
    ],
    [
      Soup,
      "Kuch chatpata",
      "Explore tangy snacks in Hinglish",
      "Kuch chatpata dikhao 300 ke andar",
    ],
    [Clock3, timely[0], timely[1].replace("Show me ", "Explore "), timely[1]],
  ] as const;
  return (
    <>
      <header>
        <a className="logo" href="/">
          <span>✳</span>Twiggy <i>Genie</i>
        </a>
        <button
          className="plain"
          disabled={busy || !profile}
          onClick={() => show("profile")}
        >
          <MapPin size={15} />
          {profile?.city || "Preferences"}
          <ChevronDown size={14} />
        </button>
        <button
          className="plain"
          id="jump"
          onClick={() => document.querySelector("aside")?.scrollIntoView()}
        >
          Bag
        </button>
        <button
          disabled={busy || !profile}
          onClick={async () => {
            if (!signedIn()) return show("account");
            try {
              await api("logout", {});
            } finally {
              save("");
              location.reload();
            }
          }}
        >
          {signedIn() ? "Sign out" : "Sign in"}
        </button>
      </header>
      <main>
        <section id="chat">
          <div id="feed" ref={feed} aria-live="polite">
            {!items.length && (
              <div id="intro">
                <img src={bowl} width="178" alt="A happy bowl of noodles" />
                <h1>
                  What are you <em>craving?</em>
                </h1>
                <p>
                  Tell me your budget, taste or timing. You’ll review every
                  order.
                </p>
                {!profile && (
                  <div className="startup" role="status">
                    {startupError ? (
                      <>
                        {startupError}{" "}
                        <button
                          className="link"
                          onClick={() => location.reload()}
                        >
                          Reconnect
                        </button>
                      </>
                    ) : (
                      <>
                        <b>Connecting to the menu…</b> The first visit can take
                        about a minute. You can type your request while you
                        wait.
                      </>
                    )}
                  </div>
                )}
                {places.length > 0 && (
                  <section className="nearby" aria-label="Open restaurants">
                    <div className="row">
                      <h2>Open in {profile?.city}</h2>
                      <button
                        className="link"
                        onClick={() => ask("Browse menus")}
                      >
                        See all {places.length} →
                      </button>
                    </div>
                    <div className="places">
                      {places.slice(0, 3).map((r) => (
                        <button key={r.id} onClick={() => ask("Menu " + r.id)}>
                          <b>{r.name}</b>
                          <span>
                            {r.cuisine} · ★ {r.rating}
                          </span>
                        </button>
                      ))}
                    </div>
                  </section>
                )}
                <div id="ideas">
                  {ideas.map(([Icon, title, subtitle, text]) => (
                    <button
                      key={title}
                      disabled={!profile}
                      onClick={() => ask(text)}
                    >
                      <Icon size={19} />
                      <b>{title}</b>
                      {subtitle}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {items.map((item, i) => (
              <Response
                item={item}
                key={i}
                ask={ask}
                disabled={
                  busy ||
                  items.slice(i + 1).some((next) => next.action !== "note")
                }
              />
            ))}
            {activity && (
              <div className="bot" role="status">
                ✳ {activity}…
              </div>
            )}
          </div>
          <form
            id="compose"
            onSubmit={(e) => {
              e.preventDefault();
              if (input.current && !busy && profile) {
                ask(input.current.value);
                input.current.value = "";
              }
            }}
          >
            <button
              type="button"
              id="menus"
              disabled={busy || !profile}
              onClick={() => ask("Browse menus")}
            >
              <Soup size={17} />
              <span>Browse </span>menus
            </button>
            <input
              id="text"
              aria-label="Message Genie"
              autoComplete="off"
              maxLength={500}
              ref={input}
              placeholder="Ask in English or Hinglish…"
              required
            />
            <button disabled={busy || !profile} id="send" aria-label="Send">
              <ArrowUp />
            </button>
          </form>
          <small>
            Simulated orders only. Search text may go to Groq. Allergen checks
            use menu labels.
          </small>
        </section>
        <aside>
          <div className="row">
            <h2>Your bag</h2>
            {!!cart?.items.length && (
              <button
                className="link"
                disabled={busy}
                onClick={() => ask("Clear bag")}
              >
                Clear
              </button>
            )}
          </div>
          <div id="bag">
            {!cart?.items.length ? (
              <div className="empty">
                <ShoppingBag size={52} strokeWidth={1.3} />
                <b>Nothing in your bag yet</b>
                <p>Ask Genie to add a dish.</p>
              </div>
            ) : (
              <>
                <div className="row">
                  <b>{cart.restaurant}</b>
                  <button
                    className="link"
                    disabled={busy}
                    onClick={() => ask("Menu")}
                  >
                    View menu
                  </button>
                </div>
                <button
                  className="link"
                  disabled={busy}
                  onClick={() => ask("Browse menus")}
                >
                  Browse other restaurants →
                </button>
                {cart.items.map((d) => (
                  <div className="item" key={d.id}>
                    <b>{d.name}</b>
                    <p>
                      {d.veg_type} · Spice {d.spice_level}/5 ·{" "}
                      <Star size={12} /> {d.rating}
                    </p>
                    <p>
                      Listed allergens ·{" "}
                      {d.allergens.map(label).join(", ") || "None"}
                    </p>
                    <div className="row">
                      <span>
                        {[-1, 1].map((n) => (
                          <span key={n}>
                            {n === 1 && " " + d.quantity + " "}
                            <button
                              aria-label={
                                (n === 1 ? "Increase " : "Decrease ") + d.name
                              }
                              disabled={busy || d.quantity + n > 50}
                              onClick={() =>
                                ask("Set " + d.id + " to " + (d.quantity + n))
                              }
                            >
                              {n === 1 ? "+" : "−"}
                            </button>
                          </span>
                        ))}
                      </span>
                      <b>₹{d.price * d.quantity}</b>
                    </div>
                  </div>
                ))}
                <div className="row">
                  <b>Total</b>
                  <b>₹{cart.total}</b>
                </div>
                <p>
                  {cart.eta_minutes} min · {cart.address}
                </p>
                <button
                  disabled={busy}
                  className="primary"
                  onClick={() => ask("Review bag")}
                >
                  Review bag
                </button>
              </>
            )}
          </div>
          <div id="preferences">
            <div className="row">
              <h3>Food preferences</h3>
              <button
                className="link"
                disabled={!profile || busy}
                onClick={() => show("profile")}
              >
                Edit
              </button>
            </div>
            {profile && (
              <p>
                {diets[profile.diet]} ·{" "}
                {profile.allergens.length
                  ? "Excludes " + profile.allergens.map(label).join(", ")
                  : "No exclusions"}{" "}
                ·{" "}
                {profile.budget ? "₹" + profile.budget + " limit" : "No limit"}
              </p>
            )}
          </div>
          <div className="row">
            <h3>Recent orders</h3>
            <button
              disabled={!profile || busy}
              className="link"
              onClick={() => ask("My usual")}
            >
              Reorder
            </button>
          </div>
          <div id="history">
            {!orders.length && <p>Your orders will appear here.</p>}
            {orders.slice(0, 4).map((o) => (
              <div className="item" key={o.order_id}>
                <b>
                  {o.restaurant} · ₹{o.total}
                </b>
                <p>
                  {label(o.status.toLowerCase())} · {o.order_id}
                </p>
                {["PLACED", "ACCEPTED"].includes(o.status) && (
                  <button
                    disabled={busy}
                    className="link"
                    onClick={() => ask("Cancel order " + o.order_id)}
                  >
                    Cancel order
                  </button>
                )}
              </div>
            ))}
          </div>
        </aside>
      </main>
      {dialog && profile && (
        <Settings
          profile={profile}
          account={dialog === "account"}
          updated={(p) => {
            setProfile(p);
            setItems([]);
          }}
          close={() => show(null)}
        />
      )}
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
