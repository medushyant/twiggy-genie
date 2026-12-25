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
  $("intro").hidden = true;
  node("p", e.message, $("chat"));
  scrollChat();
}
function scrollChat() {
  $("chat").scrollTop = $("chat").scrollHeight;
}
async function render() {
  const v = await api("cart");
  $("items").replaceChildren();
  $("count").textContent = v.items.reduce((s, i) => s + i.quantity, 0);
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
        try {
          await api("cart", { dish_id: i.dish_id, mode: "set", quantity: q });
          document.querySelectorAll("#chat button").forEach((b) => (b.disabled = true));
          await render();
        } catch (e) {
          showError(e);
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
          button("Cancel order", () => send("cancel order"), $("tracker"));
      },
    );
  } catch (e) {
    if (e.name !== "AbortError") showError(e);
  }
}
async function send(text) {
  if (!text.trim() || busy) return;
  document.querySelectorAll("#chat button").forEach((b) => (b.disabled = true));
  busy = true;
  $("prompt").value = "";
  $("intro").hidden = true;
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
    if ($("speak").checked && response && window.speechSynthesis)
      speechSynthesis.speak(new SpeechSynthesisUtterance(response.textContent));
  } catch (e) {
    showError(e);
  } finally {
    busy = false;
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
    location.reload();
  }
};
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
$("mic").hidden = !SR;
$("mic").onclick = () => {
  const sr = new SR();
  sr.lang = "en-IN";
  sr.onresult = (e) => {
    $("prompt").value = e.results[0][0].transcript;
  };
  sr.onerror = () =>
    showError(Error("Voice unavailable. Type your message instead."));
  sr.start();
};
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
  } catch {
    if (restoring && !token) return location.reload();
    $("intro").hidden = $("compose").hidden = true;
    node(
      "p",
      "Could not load your delivery profile or cart. Check your connection and try again.",
      $("chat"),
    );
    button("Retry", () => location.reload(), $("chat")).className = "primary";
  }
})();
