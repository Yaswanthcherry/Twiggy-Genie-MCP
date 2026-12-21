"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { PackageCheck, Save, ShieldCheck } from "lucide-react";
import { Navbar } from "@/components/Navbar";
import {
  type Order,
  cancelOrderApi,
  getProfileApi,
  listOrdersApi,
  updateProfileApi,
} from "@/lib/api";
import { useAuthStore } from "@/stores/authStore";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const DIETS = ["veg", "jain", "eggetarian", "nonveg"];
const ALLERGENS = ["peanut", "tree_nut", "dairy", "gluten", "soy", "sesame", "shellfish"];

export default function OrdersAndProfilePage() {
  const router = useRouter();
  const { token, hasHydrated, setProfile } = useAuthStore();

  const [orders, setOrders] = useState<Order[]>([]);
  const [city, setCity] = useState("Bengaluru");
  const [diet, setDiet] = useState("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [budget, setBudget] = useState("600");
  const [spicePref, setSpicePref] = useState("3");
  const [texturePref, setTexturePref] = useState("");
  const [savedMsg, setSavedMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!hasHydrated) return;
    if (!token) {
      router.push("/login");
      return;
    }
    listOrdersApi(token).then(setOrders).catch(() => {});
    getProfileApi(token)
      .then((p) => {
        setProfile(p);
        if (p.city) setCity(p.city);
        if (p.diet) setDiet(p.diet);
        setAllergens(p.allergens || []);
        if (p.default_budget != null) setBudget(String(p.default_budget));
        if (p.spice_pref != null) setSpicePref(String(p.spice_pref));
        if (p.texture_pref) setTexturePref(p.texture_pref);
      })
      .catch(() => {});
  }, [hasHydrated, token, router, setProfile]);

  const toggleAllergen = (a: string) => {
    setAllergens((prev) =>
      prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a]
    );
  };

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token) return;
    setSavedMsg(null);
    const updated = await updateProfileApi(token, {
      city,
      diet,
      allergens,
      default_budget: budget ? Number(budget) : null,
      spice_pref: spicePref ? Number(spicePref) : null,
      texture_pref: texturePref || null,
    });
    setProfile(updated);
    setSavedMsg("Profile saved.");
  };

  const handleCancel = async (orderId: string) => {
    if (!token) return;
    const updated = await cancelOrderApi(token, orderId);
    setOrders((prev) => prev.map((o) => (o.id === orderId ? updated : o)));
  };

  if (!hasHydrated || !token) return null;

  return (
    <div className="min-h-screen bg-[#FAF9F7]">
      <Navbar />
      <main className="mx-auto grid max-w-[1440px] grid-cols-1 gap-6 p-4 sm:p-6 lg:grid-cols-12">
        {/* Order History */}
        <section className="rounded-2xl border border-zinc-200 bg-white p-5 shadow-xs lg:col-span-7">
          <div className="mb-4 flex items-center gap-2">
            <PackageCheck className="h-5 w-5 text-[#EA580C]" />
            <h1 className="text-base font-bold text-[#18181B]">Order History</h1>
          </div>

          {orders.length === 0 ? (
            <p className="text-sm text-zinc-400">No orders placed yet.</p>
          ) : (
            <div className="space-y-3">
              {orders.map((o) => (
                <div
                  key={o.id}
                  className="rounded-xl border border-zinc-200 bg-[#FAF9F7] p-4"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <p className="font-mono text-xs text-zinc-500">
                        {o.id} • {o.restaurant_id}
                      </p>
                      <p className="mt-0.5 text-sm font-bold text-[#18181B]">
                        ₹{o.total_amount.toFixed(2)} • ETA {o.eta_minutes} mins
                      </p>
                    </div>
                    <div className="flex items-center gap-2">
                      <span
                        className={`rounded-full px-2.5 py-0.5 text-xs font-bold ${
                          o.status === "DELIVERED"
                            ? "bg-emerald-50 text-[#16A34A]"
                            : o.status === "CANCELLED"
                            ? "bg-red-50 text-[#DC2626]"
                            : "bg-orange-50 text-[#EA580C]"
                        }`}
                      >
                        {o.status}
                      </span>
                      {o.status !== "DELIVERED" && o.status !== "CANCELLED" && (
                        <button
                          type="button"
                          onClick={() => handleCancel(o.id)}
                          className="rounded-lg border border-red-200 bg-white px-2.5 py-1 text-xs font-semibold text-[#DC2626] hover:bg-red-50"
                        >
                          Cancel
                        </button>
                      )}
                    </div>
                  </div>
                  <div className="mt-2 text-xs text-zinc-600">
                    {o.items
                      .map((it) => `${it.quantity}× ${it.dish_name_snapshot}`)
                      .join(", ")}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>

        {/* Profile Editor */}
        <section className="rounded-2xl border border-zinc-200 bg-white p-5 shadow-xs lg:col-span-5">
          <div className="mb-4 flex items-center gap-2">
            <ShieldCheck className="h-5 w-5 text-[#16A34A]" />
            <h2 className="text-base font-bold text-[#18181B]">
              Safety & Taste Profile
            </h2>
          </div>

          {savedMsg && (
            <div className="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs font-semibold text-[#16A34A]">
              {savedMsg}
            </div>
          )}

          <form onSubmit={handleSaveProfile} className="space-y-4">
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label className="mb-1 block text-xs font-semibold text-zinc-700">
                  City
                </label>
                <select
                  value={city}
                  onChange={(e) => setCity(e.target.value)}
                  className="w-full rounded-xl border border-zinc-200 bg-[#FAF9F7] px-3 py-2 text-sm"
                >
                  {CITIES.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block text-xs font-semibold text-zinc-700">
                  Diet
                </label>
                <select
                  value={diet}
                  onChange={(e) => setDiet(e.target.value)}
                  className="w-full rounded-xl border border-zinc-200 bg-[#FAF9F7] px-3 py-2 text-sm"
                >
                  {DIETS.map((d) => (
                    <option key={d} value={d}>
                      {d}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label className="mb-1 block text-xs font-semibold text-zinc-700">
                  Default Budget (₹)
                </label>
                <input
                  type="number"
                  value={budget}
                  onChange={(e) => setBudget(e.target.value)}
                  className="w-full rounded-xl border border-zinc-200 bg-[#FAF9F7] px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-semibold text-zinc-700">
                  Spice Preference (1–5)
                </label>
                <input
                  type="number"
                  min={1}
                  max={5}
                  value={spicePref}
                  onChange={(e) => setSpicePref(e.target.value)}
                  className="w-full rounded-xl border border-zinc-200 bg-[#FAF9F7] px-3 py-2 text-sm"
                />
              </div>
            </div>

            <div>
              <label className="mb-1 block text-xs font-semibold text-zinc-700">
                Texture Preference
              </label>
              <input
                type="text"
                value={texturePref}
                onChange={(e) => setTexturePref(e.target.value)}
                className="w-full rounded-xl border border-zinc-200 bg-[#FAF9F7] px-3 py-2 text-sm"
              />
            </div>

            <div>
              <label className="mb-1.5 block text-xs font-semibold text-zinc-700">
                Blocked Allergens
              </label>
              <div className="flex flex-wrap gap-2">
                {ALLERGENS.map((a) => {
                  const active = allergens.includes(a);
                  return (
                    <button
                      key={a}
                      type="button"
                      onClick={() => toggleAllergen(a)}
                      className={`rounded-full border px-3 py-1 text-xs font-medium ${
                        active
                          ? "border-[#DC2626] bg-red-50 text-[#DC2626]"
                          : "border-zinc-200 bg-[#FAF9F7] text-zinc-600"
                      }`}
                    >
                      {a}
                    </button>
                  );
                })}
              </div>
            </div>

            <button
              type="submit"
              className="flex w-full items-center justify-center gap-2 rounded-xl bg-[#EA580C] py-2.5 text-sm font-semibold text-white hover:bg-orange-700"
            >
              <Save className="h-4 w-4" />
              Save Safety Profile
            </button>
          </form>
        </section>
      </main>
    </div>
  );
}
