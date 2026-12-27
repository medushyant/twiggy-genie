"""A bounded ordering agent. Natural language can retrieve items but cannot grant consent."""

import re

from mcp.server.fastmcp.exceptions import ToolError

import store
import suggestions
from catalogue import dishes, restaurants

FOODS = {d["name"].lower().split(" (")[0] for d in dishes.values()}
FOODS.update(
    {
        "biryani",
        "chicken biryani",
        "chicken",
        "paneer",
        "dal",
        "rice",
        "salad",
        "dessert",
        "noodles",
        "dosa",
        "brownie",
        "prawn",
        "khichdi",
        "paratha",
        "idli",
        "egg",
        "veg thali",
        "vada",
        "chole",
        "bhel",
        "chaat",
        "mutton",
    }
)
CUISINES = {r["cuisine"].lower() for r in restaurants.values()}
ALLERGIES = {
    "peanut": "peanuts?|groundnuts?|moongfali",
    "tree_nut": "tree[ _-]?nuts?|cashews?|almonds?",
    "gluten": "gluten|wheat",
    "soy": "soy|soya",
    "dairy": "dairy|milk",
    "shellfish": "shellfish",
    "egg": "eggs?",
}
NUM = {
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "one": 1,
    "do": 2,
    "ek": 1,
    "teen": 3,
    "chaar": 4,
    "paanch": 5,
    "ten": 10,
}


def normalize(q):
    """Normalize common Roman Hindi phrases before parsing quantities and restrictions."""
    phrases = [
        (r"\b(?:haan|han)\s+(?:kar do|order kar do|confirm karo)\b", "haan"),
        (r"\b(?:nahi|nahin)\s+(?:chahiye|karna)\b", "nahi"),
        (r"\b(?:order kahan hai|mera order kaha[n]? hai)\b", "track order"),
        (r"\b(?:order cancel karo|order cancel kar do)\b", "cancel order"),
        (r"\b(?:pichla order|wahi phir se)\b", "my usual"),
        (r"\b(?:cart dikhao|bill dikhao|cart dikha do)\b", "preview"),
        (r"\b(?:cart khali karo|cart saaf karo)\b", "clear cart"),
        (r"\b(?:anda|ande)\b", "egg"),
        (r"\b(?:doodh|dudh)\b", "dairy"),
        (r"\b(?:mungfali|moongphali|moongfali)\b", "peanut"),
        (r"\b(?:mirchi kam|kam mirch|zyada spicy nahi|kam tikha|kam teekha)\b", "mild"),
        (r"\b(?:tez mirch|teekhi|tikhi|chatpata)\b", "spicy"),
        (r"\b(?:shakahari|shaakahari)\b", "veg"),
        (
            r"\b(?:rs\.?\s*)?(\d+)\s*(?:rupaye|rupay|rupees|rs)?\s*(?:ke andar|tak|se kam|ke neeche|ke niche)\b",
            r"under \1",
        ),
        (r"\b(?:bina|without)\s+(\w+)\s+ke\b", r"without \1"),
        (r"\b(\w+)\s+ke bina\b", r"without \1"),
        (
            r"\b(?:ek|do|teen|chaar|paanch)\s+(?=plates?\b)",
            lambda m: str(NUM[m[0].strip()]) + " ",
        ),
    ]
    edit = re.fullmatch(
        r"(?:(?:isko|ise|quantity) )?(ek|do|teen|chaar|paanch|\d+)(?: plates?)? kar (?:do|dena)",
        q,
    )
    if edit:
        return f"make it {number(edit[1])}"
    for regex, value in phrases:
        q = re.sub(regex, value, q)
    return q


def number(x):
    return int(x) if x.isdigit() else NUM.get(x, 1)


def quantity(q):
    # A ceiling immediately before a food name isn't a serving count.
    q = re.sub(
        r"(?:under|within|below|budget(?: of)?|up to|less than|at most|max|₹|rs\.?)\s*₹?\s*\d+\b",
        " ",
        q,
    )
    portions = re.search(
        r"\b(\d+|one|two|three|four|five|ten)\s+(?:plates?|portions?)\b", q
    )
    if portions:
        return number(portions[1])
    m = re.search(
        r"\b(?:for|make it|change to|quantity|kar do)\s+(\d+|one|two|three|four|five|ten)\b",
        q,
    )
    if not m:
        m = re.search(
            r"\b(\d+|two|three|four|five|ten|do|ek|teen|chaar|paanch)\s+(?:(?:plates?|portions?)\s+(?:of )?)?(?:veg |jain |spicy |mild |teekha )?(?:"
            + "|".join(sorted({f.split()[0] for f in FOODS}))
            + r")\b",
            q,
        )
    return number(m[1]) if m else 1


def limits(q):
    out = {}
    for tag, regex in ALLERGIES.items():
        if re.search(
            r"\b(?:no|without|allergic to|avoid|exclude|bina)\s+(?:any )?(?:"
            + regex
            + r")\b|\b(?:"
            + regex
            + r")[ -]?(?:free|allergy|nahi|mat)\b",
            q,
        ):
            out.setdefault("exclude", []).append(tag)
    if re.search(r"\b(?:no|without|avoid) nuts?\b", q):
        out["exclude"] = sorted(set(out.get("exclude", [])) | {"tree_nut", "peanut"})
    if re.search(r"(?<!non )(?<!non-)\b(?:veg|vegetarian|shakahari|jain)\b", q):
        out["veg"] = True
    if "jain" in q:
        out["jain"] = True
    if re.search("less spicy|mild|not spicy|kam teekha|low spice", q):
        out["max_spice"] = 2
    elif re.search("spicy|teekha|teekhi|tikha|chatpata", q):
        out["min_spice"] = 4
    eta = re.search(r"(\d+)\s*(?:minutes?|mins?|minut)\b", q)
    if eta:
        out["max_eta"] = int(eta[1])
    money = re.search(
        r"(?:under|within|below|budget(?: of)?|up to|less than|at most|max|₹|rs\.?)\s*₹?\s*(\d+)\b(?!\s*min)|(\d+)\s*(?:rupees|rs|ke andar|se kam)",
        q,
    )
    if money:
        out["budget"] = int(money[1] or money[2])
    return out


async def run(uid, message, call):
    q = (
        " ".join(message.lower().strip(" .!?").split())
        .replace("biryanis", "biryani")
        .replace("2,000", "2000")
    )
    hindi = bool(
        re.search(
            r"\b(karo|chahiye|bina|mujhe|andar|teekha|tikha|haan|nahi|dikhao|kar do|kuch|mausam|khana|batao)\b",
            q,
        )
    )
    q = normalize(q)
    p = store.profile(uid)
    cid, extra = store.chat_preview(uid)
    if q in (
        "yes",
        "yes please",
        "yes place order",
        "yes confirm again",
        "confirm",
        "haan",
        "han",
        "ha",
        "haan ji",
        "yes confirm",
    ):
        if not cid:
            return "clarify", "Which meal would you like to preview first?"
        try:
            order = await call(
                "place_order", confirmation_id=cid, confirmed_again=extra
            )
        except ToolError as e:
            if "Ask again" in str(e):
                return (
                    "again",
                    "This total exceeds ₹2,000. Please say yes a second time to place it.",
                )
            raise
        if hindi:
            return (
                "placed",
                f"Order {order['order_id']} ho gaya. Updates yahin milenge.",
            )
        return "placed", f"Order {order['order_id']} placed. I’ll track it here."
    store.chat_preview(uid, "")
    if q in ("nahi", "nahin", "nahi ji", "mat karo", "rehne do"):
        return "declined", "Order nahi hua. Cart mein items abhi bhi hain."
    if q in ("no", "nope", "stop", "cancel preview"):
        return "declined", "No order placed. Your cart is still here."
    if q in (
        "track",
        "track order",
        "where is my order",
        "status",
        "cancel order",
        "cancel my order",
    ):
        order = await call("track_order")
        if "cancel" in q:
            order = await call("cancel_order", order_id=order["order_id"])
        return (
            "status",
            f"Order {order['order_id']} · {order['status'].replace('_', ' ').title()}",
        )
    cart = await call("view_cart")
    items = cart["items"]

    context = ""

    async def show():
        v = await call("preview_order")
        store.chat_preview(uid, v["confirmation_id"])
        lines = ", ".join(
            f"{i['quantity']} × {i['name']} from {i['restaurant']}" for i in v["items"]
        )
        if hindi:
            return (
                "preview",
                f"{context}{lines} · ₹{v['total']} · lagbhag {v['eta_minutes']} minute. Order karun? Haan ya nahi?",
            )
        return (
            "preview",
            f"{context}{lines} · ₹{v['total']} · about {v['eta_minutes']} min. Place this order? Say yes to confirm.",
        )

    if q in (
        "cart",
        "view cart",
        "preview",
        "checkout",
        "preview order",
        "place order",
        "order now",
    ):
        if items:
            return await show()
        return "clarify", "Your cart is empty. What would you like?"
    if q in ("clear", "clear cart", "empty cart", "remove all"):
        await call("add_to_cart", mode="clear")
        return "cleared", "Cart cleared."
    if q in (
        "usual",
        "my usual",
        "order my usual",
        "same as last time",
        "repeat last order",
    ):
        if items:
            return "clarify", "Should I clear the cart before reordering?"
        try:
            last = await call("track_order")
        except ToolError:
            return "clarify", "No past orders yet. What should we try first?"
        if last["status"] == "CANCELLED" or len(last["items"]) != 1:
            return "clarify", "Which dish would you like to repeat?"
        i = last["items"][0]
        await call("add_to_cart", dish_id=i["dish_id"], quantity=i["quantity"])
        return await show()
    n = quantity(q)
    if re.fullmatch(
        r"(make it|change to|quantity) (one|two|three|four|five|ten|\d+)", q
    ):
        if len(items) != 1:
            return "clarify", "Which dish should I change the quantity for?"
        await call("add_to_cart", dish_id=items[0]["dish_id"], quantity=n, mode="set")
        return await show()
    swap = bool(
        re.search(r"\b(swap|replace|instead|badal do|badlo)\b", q)
        or (items and ("less spicy" in q or q in ("mild karo", "mild kar do")))
    )
    target = None
    if swap:
        matches = [
            i
            for i in items
            if any(w in q for w in i["name"].lower().split() if len(w) > 3)
        ]
        if len(matches) == 1:
            target = matches[0]
        elif len(items) == 1:
            target = items[0]
        else:
            return "clarify", "Which item in the cart would you like to replace?"
        n = target["quantity"]
    f = limits(q)
    if n < 1 or n > 100:
        return "clarify", "How many servings between 1 and 100?"
    if re.search(r"\bnon[ -]?veg(?:etarian)?\b", q):
        if p.diet != "nonveg":
            return (
                "refuse",
                "Your profile excludes meat. Would you like a vegetarian option?",
            )
        meat_only = True
    else:
        meat_only = False
    if f.get("budget", 1) < 1 or f.get("max_eta", 1) < 1:
        return "clarify", "What positive price and delivery time should I use?"
    budget = min(cart["budget"], f.pop("budget", p.budget))
    rules = store.chat_rules(uid).combined(
        store.CartRules(
            budget=budget,
            **{k: v for k, v in f.items() if k in store.CartRules.model_fields},
        )
    )
    f.update(rules.model_dump(exclude={"budget"}))
    remaining = (
        budget - cart["total"] + (target["quantity"] * target["price"] if target else 0)
    )
    if n * min(i["price"] for i in dishes.values()) > remaining:
        return (
            "budget",
            f"That quantity exceeds ₹{budget}. Orders above ₹2,000 also require two approvals. Would you like fewer portions?",
        )
    f["max_price"] = remaining // n
    want = re.split(r"\b(?:for|with)\b", q)[-1] if swap else q
    want = re.sub(
        r"\b(no|without|avoid|allergic to|bina) \w+|\b\w+[- ]free\b", "", want
    )
    vendor = re.search(r"\bfrom ([a-z &]+? \d+)\b", q)
    # "Dosa from Chaat Hub 1" requests dosa. The kitchen name isn't a food filter.
    if vendor:
        want = want.replace(vendor[0], " ")
    keywords = sorted(FOODS | CUISINES, key=lambda word: (-len(word), word))
    food = next(
        (w for w in keywords if re.search(r"\b" + re.escape(w) + r"\b", want)), ""
    )
    if food in CUISINES:
        f["cuisine"] = food
    else:
        f["query"] = food
    if vendor:
        if not any(r["name"].lower() == vendor[1] for r in restaurants.values()):
            return (
                "unavailable",
                "I can’t find that restaurant in this catalogue. Would you like a nearby alternative?",
            )
        f["query"] = vendor[1]
    elif re.search(r"\bfrom\s+", q):
        return "clarify", "Which restaurant name and number should I use?"
    if target and ("less spicy" in q or "mild" in q):
        f["max_spice"] = target["spice_level"] - 1
        if not f["max_spice"]:
            return (
                "clarify",
                "That dish is already the mildest spice level. Try another dish?",
            )
    suggesting = (
        bool(
            re.search(
                r"\b(suggest|recommend|weather|mausam|kya khaun|kya khau|kuch batao)\b",
                q,
            )
        )
        and not swap
    )
    if not suggesting and not (
        vendor
        or food
        or swap
        or re.search(
            r"\b(veg|nonveg|vegetarian|jain|spicy|lunch|dinner|breakfast|mild|light|teekha|tikha)\b",
            q,
        )
    ):
        return "clarify", "Which dish or cuisine sounds good?"
    if re.search(r"\b(vegan|kosher|halal|keto)\b", q):
        return "refuse", "This catalogue cannot verify that diet. I won’t guess."
    if (
        re.search(r"\b(prawn|crab|shrimp)\b", want)
        and "shellfish" in p.allergens
        or "egg" in want
        and "egg" in p.allergens
    ):
        return (
            "refuse",
            "That request conflicts with an allergen on your profile. Would you like a different dish?",
        )
    results = await call("search_restaurants", **f)
    choices = [
        i
        for k in results["restaurants"]
        for i in k["dishes"]
        if (not target or target["dish_id"] != i["dish_id"])
        and (not meat_only or i["veg_type"] == "nonveg")
        and (not vendor or i["restaurant"].lower() == vendor[1])
        and (not vendor or not food or food in CUISINES or food in i["name"].lower())
        and (
            not items
            or (target and len(items) == 1)
            or i["restaurant_id"] == items[0]["restaurant_id"]
        )
    ]
    if not choices:
        return (
            "unavailable",
            f"I found no eligible match in {p.city} within ₹{budget}. Would you like another dish?",
        )
    if n > 1 and min(i["price"] * n for i in choices) > 2000 and p.budget < 2001:
        return (
            "budget",
            "This would exceed ₹2,000 and your budget. Choose fewer servings?",
        )
    if suggesting:
        title, chosen = await suggestions.recommend(p.city, choices)
        context = title + " · "
    else:
        chosen = min(
            choices, key=lambda i: (-i["rating"], i["price"], i["eta_minutes"])
        )
    await call(
        "add_to_cart",
        dish_id=chosen["dish_id"],
        quantity=n,
        mode="swap" if target else "add",
        replace_id=target["dish_id"] if target else None,
        limits=rules.model_dump(),
    )
    return await show()
