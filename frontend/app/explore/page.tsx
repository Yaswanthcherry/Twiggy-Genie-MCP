"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Clock, Plus, Search, ShieldAlert, ShieldCheck, Star } from "lucide-react";
import { Navbar } from "@/components/Navbar";
import {
  type Dish,
  type Restaurant,
  addCartItemApi,
  getMenuApi,
  listRestaurantsApi,
} from "@/lib/api";
import { useAuthStore } from "@/stores/authStore";

const CITIES = ["", "Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];

export default function ExplorePage() {
  const router = useRouter();
  const { token, hasHydrated, profile } = useAuthStore();

  const [city, setCity] = useState("");
  const [query, setQuery] = useState("");
  const [vegOnly, setVegOnly] = useState(false);
  const [openOnly, setOpenOnly] = useState(true);

  const [restaurants, setRestaurants] = useState<Restaurant[]>([]);
  const [selectedRest, setSelectedRest] = useState<Restaurant | null>(null);
  const [dishes, setDishes] = useState<Dish[]>([]);
  const [feedback, setFeedback] = useState<string | null>(null);

  useEffect(() => {
    if (!hasHydrated) return;
    if (!token) {
      router.push("/login");
      return;
    }
    listRestaurantsApi(token, {
      city: city || undefined,
      q: query || undefined,
      veg_type: vegOnly ? "veg" : undefined,
      is_open: openOnly ? true : undefined,
      limit: 60,
    })
      .then(setRestaurants)
      .catch(() => {});
  }, [hasHydrated, token, router, city, query, vegOnly, openOnly]);

  const openMenu = async (restId: string) => {
    if (!token) return;
    setFeedback(null);
    const data = await getMenuApi(token, restId);
    setSelectedRest(data.restaurant);
    setDishes(data.dishes);
  };

  const handleAdd = async (dish: Dish) => {
    if (!token) return;
    setFeedback(null);
    try {
      await addCartItemApi(token, {
        restaurant_id: dish.restaurant_id,
        dish_id: dish.id,
        quantity: 1,
      });
      setFeedback(`Added ${dish.name} to cart.`);
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "Could not add item");
    }
  };

  const userAllergens = new Set((profile?.allergens || []).map((a) => a.toLowerCase()));

  if (!hasHydrated || !token) return null;

  return (
    <div className="min-h-screen bg-[#FAF9F7]">
      <Navbar />
      <main className="mx-auto max-w-[1440px] p-4 sm:p-6">
        <div className="mb-6 flex flex-wrap items-center gap-3 rounded-2xl border border-zinc-200 bg-white p-4 shadow-xs">
          <div className="relative flex-1 min-w-[200px]">
            <Search className="absolute left-3 top-2.5 h-4 w-4 text-zinc-400" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search restaurants or cuisines..."
              className="w-full rounded-xl border border-zinc-200 bg-[#FAF9F7] py-2 pl-9 pr-3 text-sm outline-none focus:border-[#EA580C]"
            />
          </div>

          <select
            value={city}
            onChange={(e) => setCity(e.target.value)}
            className="rounded-xl border border-zinc-200 bg-[#FAF9F7] px-3 py-2 text-sm outline-none"
          >
            {CITIES.map((c) => (
              <option key={c || "all"} value={c}>
                {c || "All Cities"}
              </option>
            ))}
          </select>

          <label className="flex items-center gap-2 text-xs font-semibold text-zinc-700">
            <input
              type="checkbox"
              checked={vegOnly}
              onChange={(e) => setVegOnly(e.target.checked)}
              className="accent-[#16A34A]"
            />
            Veg Options
          </label>

          <label className="flex items-center gap-2 text-xs font-semibold text-zinc-700">
            <input
              type="checkbox"
              checked={openOnly}
              onChange={(e) => setOpenOnly(e.target.checked)}
              className="accent-[#EA580C]"
            />
            Open Now
          </label>
        </div>

        {feedback && (
          <div className="mb-4 rounded-xl border border-orange-200 bg-orange-50 px-4 py-2.5 text-sm font-medium text-[#EA580C]">
            {feedback}
          </div>
        )}

        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:col-span-7">
            {restaurants.map((r) => (
              <button
                key={r.id}
                type="button"
                onClick={() => openMenu(r.id)}
                className={`rounded-2xl border bg-white p-4 text-left shadow-xs transition hover:border-[#EA580C] ${
                  selectedRest?.id === r.id ? "border-[#EA580C]" : "border-zinc-200"
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-bold text-[#18181B]">{r.name}</h3>
                    <p className="text-xs text-zinc-500">
                      {r.cuisine} • {r.city}
                    </p>
                  </div>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                      r.is_open
                        ? "bg-emerald-50 text-[#16A34A]"
                        : "bg-red-50 text-[#DC2626]"
                    }`}
                  >
                    {r.is_open ? "Open" : "Closed"}
                  </span>
                </div>

                <div className="mt-3 flex items-center gap-4 text-xs text-zinc-600">
                  <span className="flex items-center gap-1 font-semibold">
                    <Star className="h-3.5 w-3.5 fill-amber-400 text-amber-400" />
                    {r.rating.toFixed(1)}
                  </span>
                  <span className="flex items-center gap-1">
                    <Clock className="h-3.5 w-3.5 text-zinc-400" />
                    {r.eta_minutes ?? r.prep_time_base} mins
                  </span>
                  <span className="font-mono text-[11px] text-zinc-400">{r.id}</span>
                </div>
              </button>
            ))}
          </div>

          <div className="rounded-2xl border border-zinc-200 bg-white p-5 shadow-xs lg:col-span-5">
            {!selectedRest ? (
              <p className="text-sm text-zinc-400">
                Select a restaurant to inspect its menu and dietary/allergen safety badges.
              </p>
            ) : (
              <div>
                <h2 className="text-base font-bold text-[#18181B]">
                  {selectedRest.name} ({selectedRest.id})
                </h2>
                <p className="mb-4 text-xs text-zinc-500">
                  {selectedRest.cuisine} • {selectedRest.city} • ETA{" "}
                  {selectedRest.eta_minutes ?? selectedRest.prep_time_base} mins
                </p>

                <div className="max-h-[65vh] space-y-2.5 overflow-y-auto pr-1">
                  {dishes.map((d) => {
                    const hasBlockedAllergen = d.allergens.some((a) =>
                      userAllergens.has(a.toLowerCase())
                    );
                    return (
                      <div
                        key={d.id}
                        className="flex items-center justify-between rounded-xl border border-zinc-100 bg-[#FAF9F7] p-3"
                      >
                        <div>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="text-sm font-semibold text-[#18181B]">
                              {d.name}
                            </span>
                            <span
                              className={`rounded px-1.5 py-0.5 text-[10px] font-bold uppercase ${
                                d.diet_type === "veg"
                                  ? "bg-emerald-50 text-[#16A34A]"
                                  : "bg-orange-50 text-[#EA580C]"
                              }`}
                            >
                              {d.diet_type}
                            </span>
                            {d.jain_friendly && (
                              <span className="flex items-center gap-0.5 rounded bg-emerald-50 px-1.5 py-0.5 text-[10px] font-bold text-[#16A34A]">
                                <ShieldCheck className="h-3 w-3" /> Jain
                              </span>
                            )}
                            {hasBlockedAllergen && (
                              <span className="flex items-center gap-0.5 rounded bg-red-50 px-1.5 py-0.5 text-[10px] font-bold text-[#DC2626]">
                                <ShieldAlert className="h-3 w-3" /> Allergen
                              </span>
                            )}
                          </div>
                          <p className="mt-1 text-xs text-zinc-500">
                            ₹{d.price} • Spice {d.spice_level}/5
                            {d.allergens.length > 0
                              ? ` • Allergens: ${d.allergens.join(", ")}`
                              : ""}
                          </p>
                        </div>

                        <button
                          type="button"
                          disabled={!selectedRest.is_open}
                          onClick={() => handleAdd(d)}
                          className="flex items-center gap-1 rounded-xl bg-[#EA580C] px-3 py-1.5 text-xs font-semibold text-white hover:bg-orange-700 disabled:opacity-40"
                        >
                          <Plus className="h-3.5 w-3.5" /> Add
                        </button>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        </div>
      </main>
    </div>
  );
}
