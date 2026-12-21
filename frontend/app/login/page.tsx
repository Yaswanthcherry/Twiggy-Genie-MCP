"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { ShieldCheck, Sparkles } from "lucide-react";
import { getProfileApi, loginApi, signupApi, updateProfileApi } from "@/lib/api";
import { useAuthStore } from "@/stores/authStore";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const DIETS = [
  { value: "veg", label: "Veg" },
  { value: "jain", label: "Jain" },
  { value: "eggetarian", label: "Eggetarian" },
  { value: "nonveg", label: "Non-Veg" },
];
const ALLERGENS = ["peanut", "tree_nut", "dairy", "gluten", "soy", "sesame", "shellfish"];

export default function LoginPage() {
  const router = useRouter();
  const { setAuth, setProfile } = useAuthStore();

  const [tab, setTab] = useState<"signup" | "login">("signup");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");

  // Mandatory safety constraints
  const [city, setCity] = useState("Bengaluru");
  const [diet, setDiet] = useState("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [defaultBudget, setDefaultBudget] = useState("600");

  // Optional taste preferences
  const [spicePref, setSpicePref] = useState("3");
  const [texturePref, setTexturePref] = useState("");

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const toggleAllergen = (a: string) => {
    setAllergens((prev) =>
      prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a]
    );
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      if (tab === "signup") {
        const res = await signupApi({
          email,
          password,
          city,
          diet,
          allergens,
          default_budget: defaultBudget ? Number(defaultBudget) : null,
        });
        setAuth(res.token, res.user_id, email);
        const updated = await updateProfileApi(res.token, {
          spice_pref: spicePref ? Number(spicePref) : null,
          texture_pref: texturePref || null,
        });
        setProfile(updated);
      } else {
        const res = await loginApi({ email, password });
        setAuth(res.token, res.user_id, email);
        const profile = await getProfileApi(res.token);
        setProfile(profile);
      }
      router.push("/");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#FAF9F7] px-4 py-10">
      <div className="w-full max-w-xl rounded-2xl border border-zinc-200 bg-white p-6 shadow-sm sm:p-8">
        <div className="mb-6 flex items-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-[#EA580C] text-white shadow-sm">
            <Sparkles className="h-6 w-6" />
          </div>
          <div>
            <h1 className="text-xl font-bold text-[#18181B]">Twiggy Genie</h1>
            <p className="text-xs text-zinc-500">
              Policy-enforced AI food concierge powered by MCP
            </p>
          </div>
        </div>

        <div className="mb-6 grid grid-cols-2 gap-1 rounded-xl bg-zinc-100 p-1">
          <button
            type="button"
            onClick={() => setTab("signup")}
            className={`rounded-lg py-2 text-sm font-semibold transition ${
              tab === "signup"
                ? "bg-white text-[#18181B] shadow-xs"
                : "text-zinc-600 hover:text-[#18181B]"
            }`}
          >
            Sign Up & Safety Setup
          </button>
          <button
            type="button"
            onClick={() => setTab("login")}
            className={`rounded-lg py-2 text-sm font-semibold transition ${
              tab === "login"
                ? "bg-white text-[#18181B] shadow-xs"
                : "text-zinc-600 hover:text-[#18181B]"
            }`}
          >
            Log In
          </button>
        </div>

        {error && (
          <div className="mb-4 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm font-medium text-[#DC2626]">
            {error}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-semibold text-zinc-700">
                Email
              </label>
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                className="w-full rounded-xl border border-zinc-200 bg-[#FAF9F7] px-3 py-2 text-sm outline-none focus:border-[#EA580C]"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold text-zinc-700">
                Password
              </label>
              <input
                type="password"
                required
                minLength={4}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••"
                className="w-full rounded-xl border border-zinc-200 bg-[#FAF9F7] px-3 py-2 text-sm outline-none focus:border-[#EA580C]"
              />
            </div>
          </div>

          {tab === "signup" && (
            <div className="space-y-4 rounded-xl border border-zinc-200 bg-[#FAF9F7] p-4">
              <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wide text-[#16A34A]">
                <ShieldCheck className="h-4 w-4" />
                <span>Mandatory Safety & Dietary Profile</span>
              </div>

              <div className="grid gap-4 sm:grid-cols-3">
                <div>
                  <label className="mb-1 block text-xs font-semibold text-zinc-700">
                    City
                  </label>
                  <select
                    value={city}
                    onChange={(e) => setCity(e.target.value)}
                    className="w-full rounded-xl border border-zinc-200 bg-white px-3 py-2 text-sm outline-none focus:border-[#EA580C]"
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
                    className="w-full rounded-xl border border-zinc-200 bg-white px-3 py-2 text-sm outline-none focus:border-[#EA580C]"
                  >
                    {DIETS.map((d) => (
                      <option key={d.value} value={d.value}>
                        {d.label}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="mb-1 block text-xs font-semibold text-zinc-700">
                    Default Budget (₹)
                  </label>
                  <input
                    type="number"
                    min={100}
                    value={defaultBudget}
                    onChange={(e) => setDefaultBudget(e.target.value)}
                    className="w-full rounded-xl border border-zinc-200 bg-white px-3 py-2 text-sm outline-none focus:border-[#EA580C]"
                  />
                </div>
              </div>

              <div>
                <label className="mb-1.5 block text-xs font-semibold text-zinc-700">
                  Allergens to Block (Hard Enforced)
                </label>
                <div className="flex flex-wrap gap-2">
                  {ALLERGENS.map((a) => {
                    const active = allergens.includes(a);
                    return (
                      <button
                        key={a}
                        type="button"
                        onClick={() => toggleAllergen(a)}
                        className={`rounded-full border px-3 py-1 text-xs font-medium transition ${
                          active
                            ? "border-[#DC2626] bg-red-50 text-[#DC2626]"
                            : "border-zinc-200 bg-white text-zinc-600 hover:border-zinc-300"
                        }`}
                      >
                        {a}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="grid gap-4 border-t border-zinc-200 pt-3 sm:grid-cols-2">
                <div>
                  <label className="mb-1 block text-xs font-semibold text-zinc-600">
                    Spice Preference (1–5, optional)
                  </label>
                  <input
                    type="number"
                    min={1}
                    max={5}
                    value={spicePref}
                    onChange={(e) => setSpicePref(e.target.value)}
                    className="w-full rounded-xl border border-zinc-200 bg-white px-3 py-2 text-sm outline-none focus:border-[#EA580C]"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs font-semibold text-zinc-600">
                    Texture Preference (optional)
                  </label>
                  <input
                    type="text"
                    value={texturePref}
                    onChange={(e) => setTexturePref(e.target.value)}
                    placeholder="crispy, creamy, light..."
                    className="w-full rounded-xl border border-zinc-200 bg-white px-3 py-2 text-sm outline-none focus:border-[#EA580C]"
                  />
                </div>
              </div>
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="w-full rounded-xl bg-[#EA580C] py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-orange-700 disabled:opacity-50"
          >
            {loading
              ? "Please wait..."
              : tab === "signup"
              ? "Create Account & Enter Workspace"
              : "Log In"}
          </button>
        </form>
      </div>
    </div>
  );
}
