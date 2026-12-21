"use client";

import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { UserProfile } from "@/lib/api";

interface AuthState {
  token: string | null;
  userId: string | null;
  email: string | null;
  profile: UserProfile | null;
  hasHydrated: boolean;
  setAuth: (token: string, userId: string, email: string) => void;
  setProfile: (profile: UserProfile) => void;
  logout: () => void;
  setHasHydrated: (v: boolean) => void;
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set) => ({
      token: null,
      userId: null,
      email: null,
      profile: null,
      hasHydrated: false,
      setAuth: (token, userId, email) => set({ token, userId, email }),
      setProfile: (profile) => set({ profile }),
      logout: () => set({ token: null, userId: null, email: null, profile: null }),
      setHasHydrated: (v) => set({ hasHydrated: v }),
    }),
    {
      name: "twiggy-genie-auth",
      onRehydrateStorage: () => (state) => {
        state?.setHasHydrated(true);
      },
    }
  )
);
