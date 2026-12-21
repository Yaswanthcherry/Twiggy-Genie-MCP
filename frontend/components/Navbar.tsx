"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Compass, LogOut, MessageSquare, PackageCheck, ShieldCheck, Sparkles } from "lucide-react";
import { useAuthStore } from "@/stores/authStore";

export function Navbar() {
  const pathname = usePathname();
  const router = useRouter();
  const { profile, email, logout } = useAuthStore();

  const handleLogout = () => {
    logout();
    router.push("/login");
  };

  const navItems = [
    { href: "/", label: "Genie Workspace", icon: MessageSquare },
    { href: "/explore", label: "Explore", icon: Compass },
    { href: "/orders", label: "Orders & Profile", icon: PackageCheck },
  ];

  return (
    <header className="sticky top-0 z-30 border-b border-zinc-200/80 bg-[#FAF9F7]/95 backdrop-blur">
      <div className="mx-auto flex max-w-[1440px] items-center justify-between px-4 py-3 sm:px-6">
        <div className="flex items-center gap-6">
          <Link href="/" className="flex items-center gap-2">
            <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-[#EA580C] text-white shadow-sm">
              <Sparkles className="h-5 w-5" />
            </span>
            <div>
              <span className="text-base font-bold tracking-tight text-[#18181B]">
                Twiggy Genie
              </span>
              <span className="ml-2 hidden rounded-full bg-orange-100 px-2 py-0.5 text-[11px] font-semibold text-[#EA580C] sm:inline-block">
                MCP Safe
              </span>
            </div>
          </Link>

          <nav className="flex items-center gap-1">
            {navItems.map((item) => {
              const Icon = item.icon;
              const active = pathname === item.href;
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm font-medium transition ${
                    active
                      ? "bg-[#EA580C]/10 text-[#EA580C]"
                      : "text-zinc-600 hover:bg-zinc-100 hover:text-[#18181B]"
                  }`}
                >
                  <Icon className="h-4 w-4" />
                  <span className="hidden sm:inline">{item.label}</span>
                </Link>
              );
            })}
          </nav>
        </div>

        <div className="flex items-center gap-3">
          {profile && (
            <div className="hidden items-center gap-2 rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs font-medium text-[#16A34A] md:flex">
              <ShieldCheck className="h-3.5 w-3.5" />
              <span>{profile.city || "Any City"}</span>
              <span>•</span>
              <span className="uppercase">{profile.diet || "any"}</span>
              {profile.allergens.length > 0 && (
                <>
                  <span>•</span>
                  <span className="text-[#DC2626]">
                    No {profile.allergens.join(", ")}
                  </span>
                </>
              )}
            </div>
          )}

          {email && (
            <span className="hidden text-xs text-zinc-500 lg:inline">{email}</span>
          )}

          <button
            onClick={handleLogout}
            className="flex items-center gap-1.5 rounded-lg border border-zinc-200 bg-white px-3 py-1.5 text-xs font-medium text-zinc-700 transition hover:bg-zinc-50"
          >
            <LogOut className="h-3.5 w-3.5" />
            <span>Sign out</span>
          </button>
        </div>
      </div>
    </header>
  );
}
