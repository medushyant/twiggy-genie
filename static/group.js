// Invitations grant access to a draft, never a host session or checkout.
(() => {
  const dialog = $("group"),
    error = $("groupError"),
    select = $("chooseKitchen");
  const slot = "twiggy.group";
  let key = sessionStorage.getItem(slot),
    state,
    writing = false,
    timer,
    epoch = 0;
  const steps = new Map();
  const request = (path, body = {}) => api("group/" + path, { key, ...body });
  function remember(value) {
    key = value;
    if (key) sessionStorage.setItem(slot, key);
    else sessionStorage.removeItem(slot);
    const label = key ? "Reopen group" : "Group order";
    $("groupOpen").textContent = $("invite").textContent = label;
  }
  function refreshButtons() {
    for (const [id, { count, minus, plus, price }] of steps) {
      const n = state.mine[id] || 0;
      count.textContent = n;
      minus.disabled = writing || !n;
      plus.disabled = writing || price > state.remaining || n >= 100;
    }
    $("mergeGroup").disabled = writing || !state?.people;
    for (const id of ["endGroup", "resetGroup", "createGroup", "leaveGroup"])
      $(id).disabled = writing;
  }
  function draw(data) {
    state = data;
    const total = $("groupTotal");
    total.replaceChildren();
    node(
      "strong",
      "₹" + state.total + " together · ₹" + state.remaining + " left",
      total,
    );
    node(
      "small",
      state.items.map((i) => i.quantity + " × " + i.name).join(", ") ||
        "No dishes yet",
      total,
    );
    $("groupHint").textContent =
      "Your portions · " + state.people + " contributing";
    refreshButtons();
  }
  function showMenu(dishes) {
    steps.clear();
    const list = $("portions");
    list.replaceChildren();
    if (!dishes.length)
      node("p", "No dishes match both profiles at this kitchen.", list);
    for (const d of dishes) {
      const row = node("div", "", list, "portion"),
        info = node("div", "", row);
      node("strong", d.name, info);
      node(
        "small",
        "₹" + d.price + " · " + d.veg_type + " · Spice " + d.spice_level + "/5",
        info,
      );
      node(
        "small",
        d.allergens.length
          ? "Contains " + d.allergens.join(", ")
          : "No listed allergens",
        info,
      );
      const bar = node("div", "", row, "steps");
      const change = (by) =>
        run(async () =>
          draw(
            await request("pick", {
              dish_id: d.dish_id,
              quantity: (state.mine[d.dish_id] || 0) + by,
            }),
          ),
        );
      const minus = button("−", () => change(-1), bar),
        count = node("b", "0", bar),
        plus = button("+", () => change(1), bar);
      minus.ariaLabel = "Remove " + d.name;
      plus.ariaLabel = "Add " + d.name;
      steps.set(d.dish_id, { minus, plus, count, price: d.price });
    }
  }
  function reset() {
    epoch++;
    clearInterval(timer);
    state = null;
    steps.clear();
    $("portions").replaceChildren();
    $("leaveGroup").hidden = true;
    $("room").hidden = $("roomActions").hidden = $("resetGroup").hidden = true;
    $("copyInvite").textContent = "Copy link";
    $("inviteUrl").value = "";
  }
  async function setup() {
    reset();
    select.replaceChildren();
    $("setupGroup").hidden = false;
    const cart = await api("cart");
    const available = kitchens.length
      ? kitchens
      : (await api("restaurants")).restaurants;
    for (const k of available) {
      if (cart.items.length && cart.items[0].restaurant_id !== k.restaurant_id)
        continue;
      node("option", k.name + " · " + k.cuisine, select).value =
        k.restaurant_id;
    }
    if (!select.options.length)
      throw Error("No matching kitchens for this profile.");
  }
  async function failed(e) {
    if (/expired or closed/.test(e.message)) {
      remember(null);
      try {
        await setup();
      } catch {
        reset();
      }
    }
    if (e.message.includes("already open")) $("resetGroup").hidden = false;
    error.textContent = e.message;
  }
  async function run(fn) {
    if (writing) return;
    writing = true;
    epoch++;
    error.textContent = "";
    refreshButtons();
    try {
      await fn();
    } catch (e) {
      await failed(e);
    } finally {
      writing = false;
      refreshButtons();
    }
  }
  let polling = false;
  async function poll() {
    if (writing || polling || document.hidden || !dialog.open) return;
    polling = true;
    const ticket = epoch;
    try {
      const next = await request("view");
      if (ticket !== epoch) return;
      if (next.revision !== state.revision) draw(next);
      if (error.dataset.offline) {
        delete error.dataset.offline;
        error.textContent = "";
      }
    } catch (e) {
      if (ticket !== epoch) return;
      error.dataset.offline = "1";
      await failed(e);
    } finally {
      polling = false;
    }
  }
  async function join() {
    const [data, menu] = await Promise.all([request("view"), request("menu")]);
    remember(key);
    $("setupGroup").hidden = true;
    $("leaveGroup").hidden = true;
    $("room").hidden = false;
    $("roomInfo").textContent =
      data.kitchen +
      " · " +
      data.city +
      " · closes " +
      new Date(data.expires * 1000).toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit",
      });
    $("leaveGroup").hidden = data.host;
    $("shareRow").hidden = $("roomActions").hidden = !data.host;
    if (data.host) $("inviteUrl").value = location.origin + "/#join=" + key;
    $("roomRole").textContent = data.host
      ? "Share this link. Moving to your cart closes the group. You’ll confirm separately."
      : "Choose your portions for the host’s delivery. Only the host checks out. Your profile: " +
        current.diet +
        " · " +
        (current.allergens.join(", ") || "no saved allergens") +
        ".";
    showMenu(menu.dishes);
    draw(data);
    if (dialog.open) timer = setInterval(poll, 2500);
  }
  function open() {
    if (busy || writing) return;
    reset();
    $("setupGroup").hidden = true;
    dialog.showModal();
    run(async () => {
      await ready;
      if (key) await join();
      else await setup();
    });
  }
  $("groupOpen").onclick = $("invite").onclick = open;
  $("closeGroup").onclick = () => dialog.close();
  dialog.onclose = () => {
    epoch++;
    clearInterval(timer);
  };
  $("createGroup").onclick = () =>
    run(async () => {
      const result = await api("group/start", { restaurant_id: select.value });
      remember(result.key);
      await join();
    });
  $("copyInvite").onclick = async () => {
    try {
      await navigator.clipboard.writeText($("inviteUrl").value);
      $("copyInvite").textContent = "Copied!";
    } catch {
      $("inviteUrl").select();
      error.textContent = "Copy the selected link to invite friends.";
    }
  };
  $("leaveGroup").onclick = () =>
    run(async () => {
      await request("leave");
      remember(null);
      dialog.close();
    });
  $("endGroup").onclick = $("resetGroup").onclick = () =>
    run(async () => {
      await api("group/end", {});
      remember(null);
      await setup();
    });
  $("mergeGroup").onclick = () =>
    run(async () => {
      await request("merge", { revision: state.revision });
      remember(null);
      dialog.close();
      await send("preview");
    });
  function checkLink() {
    const match = location.hash.match(/^#join=([A-Za-z0-9_-]{32})$/);
    if (!match || writing) return;
    history.replaceState(null, "", location.pathname);
    remember(match[1]);
    open();
  }
  remember(key);
  window.addEventListener("hashchange", checkLink);
  checkLink();
})();
