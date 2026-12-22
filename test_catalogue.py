from catalogue import Profile, check, eta, dishes, restaurants


def test_integrity():
    assert len(dishes) == 3000 and len(restaurants) == 120
    assert all("description" not in r for r in restaurants.values())
    assert all(d["restaurant_id"] in restaurants for d in dishes.values())


def test_safety():
    p = Profile(city="Bengaluru", diet="veg", allergens=["peanuts"])
    d = dishes["D0001"]
    assert check(p, d) is None and eta(p, d) > d["prep_minutes"]
    assert check(p, dishes["D0002"])
    assert check(p, {**d, "allergens": ["peanut"]})
    assert check(p.model_copy(update={"diet": "jain"}), d)
    assert check(p.model_copy(update={"city": "Delhi"}), d)
