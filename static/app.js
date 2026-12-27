const $ = (id) => document.getElementById(id);
let token = sessionStorage.getItem("twiggy"),
  current,
  busy = false,
  stream;
const node = (tag, text, parent, cls) => {
  const x = document.createElement(tag);
  x.textContent = text;
  if (cls) x.className = cls;
  parent.append(x);
  return x;
};
const button = (text, fn, parent) => {
  const b = node("button", text, parent);
  b.type = "button";
  b.onclick = fn;
  return b;
};
async function api(path, data, method, signal) {
  const res = await fetch("/api/" + path, {
    method: method || (data ? "POST" : "GET"),
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: "Bearer " + token } : {}),
    },
    body: data ? JSON.stringify(data) : undefined,
    signal,
  });
  if (!res.ok) {
    let err = (await res.json()).detail;
    if (res.status === 401) {
      sessionStorage.removeItem("twiggy");
      token = null;
    }
    throw Error(
      typeof err === "string"
        ? err
        : err?.[0]?.msg || "Please check your inputs.",
    );
  }
  return res.headers.get("content-type").includes("text/event-stream")
    ? res.body
    : res.json();
}
async function consume(body, fn) {
  let buffer = "";
  for await (const part of body.pipeThrough(new TextDecoderStream())) {
    buffer += part;
    const lines = buffer.split("\n");
    buffer = lines.pop();
    lines
      .filter((line) => line.startsWith("data: "))
      .forEach((line) => fn(JSON.parse(line.slice(6))));
  }
}
function showError(e) {
  openChat();
  node("p", e.message, $("chat"));
  scrollChat();
}
window.addEventListener("resize", () => {
  if (document.body.dataset.view === "chat") scrollChat();
});
function scrollChat() {
  $("chat").scrollTop = $("chat").scrollHeight;
}
async function render() {
  const v = await api("cart");
  $("items").replaceChildren();
  $("count").textContent = v.items.reduce((s, i) => s + i.quantity, 0);
  const count = $("count").textContent;
  document.querySelector("#cartLink b").textContent = count;
  $("cartLink").ariaLabel =
    "View cart " + count + (count === "1" ? " item" : " items");
  $("delivery").textContent = [
    current.city,
    current.diet,
    "₹" + v.budget + " limit",
    ...current.allergens.map((a) => "no " + a),
  ].join(" · ");
  $("profile").textContent = current.city + " ⌄";
  $("logout").hidden = false;
  for (const i of v.items) {
    node("strong", i.name, $("items"));
    node(
      "small",
      i.restaurant +
        " · " +
        i.eta_minutes +
        " min · spice " +
        i.spice_level +
        "/5",
      $("items"),
    );
    const l = node("div", "", $("items"), "line");
    function change(q) {
      return async () => {
        if (busy) return;
        setBusy(true);
        try {
          await api("cart", { dish_id: i.dish_id, mode: "set", quantity: q });
          document
            .querySelectorAll("#chat button")
            .forEach((b) => (b.disabled = true));
          await render();
        } catch (e) {
          showError(e);
        } finally {
          setBusy(false);
        }
      };
    }
    button("−", change(i.quantity - 1), l).ariaLabel = "Remove one " + i.name;
    node("span", i.quantity + " × ₹" + i.price, l);
    button("+", change(i.quantity + 1), l).ariaLabel = "Add one " + i.name;
    node("b", "₹" + i.quantity * i.price, l);
  }
  $("sum").textContent = v.total ? "Total   ₹" + v.total : "";
  $("preview").disabled = !v.total;
  $("clear").hidden = !v.total;
}
// An SSE status can arrive while chat is still refreshing the cart.
// Never offer an enabled cancel action if send() would discard it.
function setBusy(value) {
  busy = value;
  const cancel = $("tracker").querySelector("button");
  if (cancel) cancel.disabled = value;
  $("compose").querySelector(".primary").disabled = value;
  $("chat").setAttribute("aria-busy", String(value));
}

async function track(id) {
  stream?.abort();
  stream = new AbortController();
  try {
    await consume(
      await api("orders/" + id + "/events", null, "GET", stream.signal),
      (evt) => {
        const msg = evt.status.replaceAll("_", " ");
        $("tracker").hidden = false;
        $("tracker").textContent = "Order " + id.slice(0, 6) + " · " + msg;
        node("small", "Delivery update   /   " + msg, $("chat"));
        scrollChat();
        if (["ACCEPTED", "PLACED"].includes(evt.status))
          button(
            "Cancel order",
            () => send("cancel order"),
            $("tracker"),
          ).disabled = busy;
      },
    );
  } catch (e) {
    if (e.name !== "AbortError") showError(e);
  }
}
async function send(text) {
  if (!text.trim() || busy) return;
  if (listening) {
    const sr = listening;
    listening = null;
    sr.abort();
    $("mic").setAttribute("aria-pressed", "false");
  }
  voiceStatus.textContent = "";
  document.querySelectorAll("#chat button").forEach((b) => (b.disabled = true));
  setBusy(true);
  $("prompt").value = "";
  openChat();
  const chat = $("chat");
  node("p", text, chat, "mine");
  scrollChat();
  let response, outcome;
  try {
    await ready;
    await consume(await api("chat", { message: text }), (e) => {
      if (e.tool)
        node(
          "small",
          "↳ " +
            e.tool.replaceAll("_", " ") +
            (e.arguments.dish_id ? " · " + e.arguments.dish_id : ""),
          chat,
        );
      if (e.delta) {
        if (!response) response = node("p", "", chat);
        response.textContent += e.delta;
      }
      if (e.tracking) track(e.tracking);
      if (e.outcome) outcome = e.outcome;
      scrollChat();
    });
    await render();
    if (["preview", "again"].includes(outcome)) {
      const controls = node("div", "", chat);
      button(
        outcome === "again" ? "Yes, confirm again" : "Yes, place order",
        () => send("yes"),
        controls,
      ).className = "primary";
      button("No thanks", () => send("no"), controls);
    }
    if (response?.textContent.includes("°C")) {
      const met = response.textContent.includes("MET Norway forecast");
      const source = met ? "MET Norway" : "Open-Meteo";
      const credit = node("a", "Weather summary from " + source, chat);
      credit.href = met ? "https://www.met.no/en" : "https://open-meteo.com/";
      const license = node("a", " · CC BY 4.0", chat);
      license.href = "https://creativecommons.org/licenses/by/4.0/";
      for (const link of [credit, license]) {
        link.rel = "noopener noreferrer";
        link.target = "_blank";
      }
    }
    if ($("speak").checked && response && window.speechSynthesis) {
      speechSynthesis.cancel();
      const reply = new SpeechSynthesisUtterance(
        response.textContent.replaceAll("₹", " rupees "),
      );
      reply.lang = "en-IN";
      reply.onerror = (event) => {
        if (!["canceled", "interrupted"].includes(event.error))
          voiceStatus.textContent = "Audio unavailable. Read the reply above.";
      };
      speechSynthesis.speak(reply);
    }
  } catch (e) {
    showError(e);
  } finally {
    setBusy(false);
    scrollChat();
    $("prompt").focus({ preventScroll: true });
  }
}
$("chat").addEventListener("click", (e) => {
  if (e.target.tagName === "BUTTON") e.target.parentNode.remove();
});
$("compose").onsubmit = (e) => {
  e.preventDefault();
  send($("prompt").value);
};
$("preview").onclick = () => send("preview");
$("clear").onclick = () => send("clear cart");
for (const b of $("chips").children) b.onclick = () => send(b.textContent);
for (const v of [
  "peanut",
  "dairy",
  "soy",
  "gluten",
  "shellfish",
  "egg",
  "tree_nut",
]) {
  const l = node("label", "", $("allergies"));
  const input = node("input", "", l);
  input.type = "checkbox";
  input.value = v;
  l.append(v.replace("_", " "));
}
const checks = Array.from($("allergies").querySelectorAll("input"));
const keys = ["city", "diet", "budget", "address", "lat", "lng"];
$("mode").onchange = () => {
  const mode = $("mode").value;
  $("fields").hidden = mode === "Log in";
  $("creds").hidden = ["Guest", "Update"].includes(mode);
  $("pw").required = $("username").required = !$("creds").hidden;
};
$("profile").onclick = () => {
  if (busy) return;
  if (current) {
    for (const k of keys) $(k).value = current[k] ?? "";
    for (const check of checks)
      check.checked = current.allergens.includes(check.value);
  }
  $("mode").value = token ? "Update" : "Guest";
  $("mode").lastElementChild.disabled = !token;
  $("mode").onchange();
  $("error").textContent = "";
  $("settings").showModal();
};
$("close").onclick = () => $("settings").close();
$("prefs").onsubmit = async (e) => {
  e.preventDefault();
  try {
    const p = Object.fromEntries(keys.map((k) => [k, $(k).value || null]));
    p.allergens = checks.filter((b) => b.checked).map((b) => b.value);
    const mode = $("mode").value;
    const credentials = {
      username: $("username").value,
      password: $("pw").value,
    };
    if (mode === "Update") await api("profile", p, "PUT");
    else {
      const x =
        mode === "Guest"
          ? await api("eval/token", p)
          : mode === "Sign up"
            ? await api("signup", { ...credentials, profile: p })
            : await api("login", credentials);
      sessionStorage.removeItem("twiggy.group");
      token = x.token;
      sessionStorage.setItem("twiggy", token);
    }
    $("pw").value = "";
    location.reload();
  } catch (err) {
    $("error").textContent = err.message;
  }
};
$("logout").onclick = async () => {
  try {
    await api("logout", {});
  } finally {
    sessionStorage.removeItem("twiggy");
    sessionStorage.removeItem("twiggy.group");
    location.reload();
  }
};
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
const voiceStatus = node("span", "", $("compose"));
voiceStatus.id = "voiceStatus";
voiceStatus.setAttribute("role", "status");
let listening;
$("speak").disabled = !window.speechSynthesis;
$("speak").onchange = () => {
  if (!$("speak").checked) window.speechSynthesis?.cancel();
};
$("mic").hidden = !SR;
$("mic").onclick = () => {
  if (listening) {
    listening.stop();
    return;
  }
  if (busy) return;
  window.speechSynthesis?.cancel();
  const sr = new SR();
  listening = sr;
  sr.lang = "en-IN";
  sr.interimResults = false;
  $("mic").setAttribute("aria-pressed", "true");
  voiceStatus.textContent = "Listening… Tap the mic to stop.";
  const done = () => {
    if (listening !== sr) return;
    listening = null;
    $("mic").setAttribute("aria-pressed", "false");
    if (voiceStatus.textContent.startsWith("Listening"))
      voiceStatus.textContent = "";
  };
  sr.onresult = (e) => {
    if (listening !== sr) return;
    const transcript = e.results[0][0].transcript.trim();
    if (!transcript) return;
    const field = $("prompt");
    field.value = (field.value.trim() + " " + transcript)
      .trim()
      .slice(0, field.maxLength);
    if (window.speechSynthesis) $("speak").checked = true;
    voiceStatus.textContent = "Check your message, then tap Send.";
    field.focus({ preventScroll: true });
  };
  sr.onerror = () => {
    if (listening === sr)
      voiceStatus.textContent =
        "Voice unavailable. Type your message or allow microphone access.";
    done();
  };
  sr.onend = done;
  try {
    sr.start();
  } catch {
    sr.onerror();
  }
};
$("prompt").addEventListener("input", () => {
  if (!listening) voiceStatus.textContent = "";
});
const compact = window.matchMedia("(max-width: 600px)");
function updatePrompt() {
  $("prompt").placeholder = compact.matches
    ? "Ask Genie for a dish…"
    : "Ask Genie for a dish, budget or delivery time";
}
compact.addEventListener("change", updatePrompt);
updatePrompt();

function openChat(cart = false) {
  document.body.dataset.view = "chat";
  document.querySelector("#switch span").textContent = $("switch").ariaLabel =
    "Discover";
  $("chat").after($("compose"));
  scrollChat();
  if (cart && window.innerWidth <= 820) $("basket").scrollIntoView();
  else window.scrollTo(0, 0);
}
function browse() {
  if (busy || $("compose").hidden) return;
  document.body.dataset.view = "browse";
  document.querySelector("#switch span").textContent = $("switch").ariaLabel =
    "Chat with Genie";
  $("heroSlot").append($("compose"));
  window.scrollTo(0, 0);
}
$("home").onclick = $("back").onclick = browse;
$("switch").onclick = () =>
  document.body.dataset.view === "browse" ? openChat() : browse();
$("cartLink").onclick = () => openChat(true);
$("dismiss").onclick = () => $("menu").close();
browse();
const ready = (async () => {
  const restoring = Boolean(token);
  try {
    if (!token) {
      token = (
        await api("eval/token", { diet: "veg", city: "Bengaluru", budget: 500 })
      ).token;
      sessionStorage.setItem("twiggy", token);
    }
    current = await api("profile");
    await render();
    loadKitchens();
  } catch {
    if (restoring && !token) return location.reload();
    openChat();
    $("compose").hidden = true;
    node(
      "p",
      "Could not load your delivery profile or cart. Check your connection and try again.",
      $("chat"),
    );
    button("Retry", () => location.reload(), $("chat")).className = "primary";
  }
})();

// The sprite depicts food styles. Availability and prices always come from the API.
const pictures = {
  Biryani: 0,
  "South Indian": 1,
  "North Indian": 2,
  "Street Food": 3,
  Chinese: 4,
  Desserts: 5,
  Healthy: 6,
  Seafood: 8,
};
const shortcuts = [
  ["Biryani", 0],
  ["Dosa", 1],
  ["Paneer", 2],
  ["Pav Bhaji", 3],
  ["Noodles", 4],
  ["Gulab Jamun", 5],
  ["Salad", 6],
  ["Paratha", 7],
  ["Prawn", 8],
];
let kitchens = [],
  selected = "";
function picture(parent, index) {
  const pic = node("span", "", parent, "photo");
  pic.style.backgroundPosition =
    (index % 3) * 50 + "% " + Math.floor(index / 3) * 50 + "%";
  pic.ariaHidden = "true";
  return pic;
}
function matches(d, query) {
  return d.name.toLowerCase().includes(query.toLowerCase());
}
async function loadKitchens() {
  try {
    kitchens = (await api("restaurants")).restaurants;
    $("categories").replaceChildren();
    for (const [label, index] of shortcuts) {
      if (!kitchens.some((k) => k.dishes.some((d) => matches(d, label))))
        continue;
      const b = button(
        "",
        () => {
          selected = selected === label ? "" : label;
          updateResults();
        },
        $("categories"),
      );
      picture(b, index);
      node("span", label, b);
    }
    updateResults();
  } catch {
    $("summary").textContent = "Couldn't load menus. ";
    button("Try again", loadKitchens, $("summary"));
  }
}
function toggleFilter(e) {
  const b = e.currentTarget;
  b.ariaPressed = String(b.ariaPressed !== "true");
  updateResults();
}
$("affordable").onclick = $("quick").onclick = toggleFilter;
$("sort").onchange = updateResults;
$("reset").onclick = () => {
  selected = "";
  $("affordable").ariaPressed = $("quick").ariaPressed = "false";
  $("sort").selectedIndex = 0;
  updateResults();
};
function updateResults() {
  const fast = $("quick").ariaPressed === "true",
    cheap = $("affordable").ariaPressed === "true";
  const sort = $("sort").value;
  $("reset").hidden = !selected && !fast && !cheap && !$("sort").selectedIndex;
  for (const b of $("categories").children)
    b.ariaPressed = String(selected === b.textContent);
  const results = [];
  const seen = new Map();
  for (const k of kitchens) {
    const dishes = k.dishes.filter(
      (d) =>
        matches(d, selected) &&
        (!fast || d.eta_minutes <= 30) &&
        (!cheap || d.price < 200),
    );
    if (!dishes.length) continue;
    const rank = seen.get(k.cuisine) || 0;
    seen.set(k.cuisine, rank + 1);
    results.push({
      ...k,
      dishes,
      rank,
      time: Math.min(...dishes.map((d) => d.eta_minutes)),
      min: Math.min(...dishes.map((d) => d.price)),
    });
  }
  // Default to a mix of cuisines, retaining rating order within each round.
  if (sort === "Recommended") results.sort((a, b) => a.rank - b.rank);
  if (sort === "Fastest") results.sort((a, b) => a.time - b.time);
  if (sort === "Lowest price") results.sort((a, b) => a.min - b.min);
  $("near").textContent = (selected || "Restaurants") + " in " + current.city;
  $("summary").textContent = results.length
    ? results.length +
      " open · " +
      current.diet +
      " · ₹" +
      current.budget +
      " budget"
    : "No matching kitchens. Try clearing filters or changing your delivery profile.";
  $("restaurants").replaceChildren();
  for (const k of results) {
    const b = button("", () => showMenu(k), $("restaurants"));
    const photo = picture(
      b,
      shortcuts.find(([label]) => label === selected)?.[1] ??
        pictures[k.cuisine] ??
        7,
    );
    node("span", "From ₹" + k.min, photo);
    const title = node("span", "", b, "asideHead");
    node("strong", k.name, title);
    node("span", "★ " + k.rating.toFixed(1), title, "rating");
    node("span", k.cuisine + "  ·  " + k.time + " min+", b, "meta");
  }
  if (!results.length)
    button("Delivery profile", () => $("profile").click(), $("restaurants"));
}
function showMenu(k) {
  $("kitchen").textContent = k.name;
  $("kitchenDetails").textContent =
    k.cuisine +
    " · ★ " +
    k.rating +
    " · " +
    k.dishes.length +
    " matching dishes";
  $("dishes").replaceChildren();
  $("menuError").textContent = "";
  for (const d of k.dishes) {
    const row = node("div", "", $("dishes"), "line");
    const info = node("div", "", row);
    node("strong", d.name, info);
    node(
      "div",
      "₹" +
        d.price +
        " · " +
        d.eta_minutes +
        " min · " +
        d.veg_type +
        (d.jain_friendly ? " · Jain" : "") +
        " · Spice " +
        d.spice_level +
        "/5",
      info,
    );
    node(
      "small",
      "Allergen tags · " +
        (d.allergens.join(", ").replaceAll("_", " ") || "None listed"),
      info,
    );
    const add = button(
      "Add +",
      async () => {
        if (busy) return;
        setBusy(true);
        add.disabled = true;
        try {
          await api("cart", { dish_id: d.dish_id });
          document
            .querySelectorAll("#chat button")
            .forEach((b) => (b.disabled = true));
          $("menu").close();
          node(
            "p",
            "Added " +
              d.name +
              " from " +
              k.name +
              ". Review the cart when you’re ready.",
            $("chat"),
          );
          openChat(true);
          await render();
        } catch (e) {
          if (!$("menu").open) showError(e);
          else $("menuError").textContent = e.message;
        } finally {
          setBusy(false);
          add.disabled = false;
        }
      },
      row,
    );
    add.ariaLabel = "Add " + d.name;
  }
  $("menu").showModal();
  $("menu").scrollTop = 0;
}
