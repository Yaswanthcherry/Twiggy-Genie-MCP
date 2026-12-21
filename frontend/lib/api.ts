export const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";

export interface UserProfile {
  user_id: string;
  city: string | null;
  address: string | null;
  diet: string | null;
  allergens: string[];
  default_budget: number | null;
  spice_pref: number | null;
  texture_pref: string | null;
  favorite_restaurants: string[];
}

export interface Restaurant {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  description: string;
  rating: number;
  lat: number;
  lng: number;
  is_open: boolean;
  prep_time_base: number;
  open_hours: string | null;
  price_band: number | null;
  eta_minutes: number | null;
}

export interface Dish {
  id: string;
  restaurant_id: string;
  name: string;
  price: number;
  diet_type: string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  prep_time: number;
  popularity_score: number;
  is_available: boolean;
}

export interface CartItem {
  id: string;
  dish_id: string;
  dish_name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
}

export interface Cart {
  id: string;
  user_id: string;
  restaurant_id: string | null;
  version: number;
  updated_at: string;
  items: CartItem[];
  total_amount: number;
}

export interface OrderItem {
  id: string;
  dish_id: string;
  dish_name_snapshot: string;
  unit_price_snapshot: number;
  quantity: number;
}

export interface OrderStatusEvent {
  id: string;
  status: string;
  timestamp: string;
}

export interface Order {
  id: string;
  user_id: string;
  restaurant_id: string;
  total_amount: number;
  eta_minutes: number;
  status: string;
  created_at: string;
  items: OrderItem[];
  status_events: OrderStatusEvent[];
}

export interface SSEEvent {
  event: string;
  data: Record<string, unknown>;
}

async function apiFetch<T>(
  path: string,
  token: string | null,
  init: RequestInit = {}
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  const res = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers,
  });

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (body?.detail) detail = String(body.detail);
    } catch {
      // ignore non-json
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export async function signupApi(payload: {
  email: string;
  password: string;
  city?: string;
  diet?: string;
  allergens?: string[];
  default_budget?: number | null;
}): Promise<{ token: string; user_id: string }> {
  return apiFetch("/api/auth/signup", null, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function loginApi(payload: {
  email: string;
  password: string;
}): Promise<{ token: string; user_id: string }> {
  return apiFetch("/api/auth/login", null, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function getProfileApi(token: string): Promise<UserProfile> {
  return apiFetch("/api/me/profile", token);
}

export async function updateProfileApi(
  token: string,
  payload: Partial<Omit<UserProfile, "user_id" | "favorite_restaurants">>
): Promise<UserProfile> {
  return apiFetch("/api/me/profile", token, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function listRestaurantsApi(
  token: string,
  params: {
    city?: string;
    cuisine?: string;
    veg_type?: string;
    jain_friendly?: boolean;
    max_price?: number;
    min_rating?: number;
    max_eta?: number;
    is_open?: boolean;
    q?: string;
    limit?: number;
  } = {}
): Promise<Restaurant[]> {
  const qs = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== "") {
      qs.set(k, String(v));
    }
  });
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch(`/api/restaurants${suffix}`, token);
}

export async function getMenuApi(
  token: string,
  restaurantId: string
): Promise<{ restaurant: Restaurant; dishes: Dish[] }> {
  return apiFetch(`/api/restaurants/${restaurantId}/menu`, token);
}

export async function getCartApi(token: string): Promise<Cart> {
  return apiFetch("/api/cart", token);
}

export async function addCartItemApi(
  token: string,
  payload: { restaurant_id: string; dish_id: string; quantity: number }
): Promise<Cart> {
  return apiFetch("/api/cart/items", token, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateCartItemApi(
  token: string,
  itemId: string,
  quantity: number
): Promise<Cart> {
  return apiFetch(`/api/cart/items/${itemId}`, token, {
    method: "PATCH",
    body: JSON.stringify({ quantity }),
  });
}

export async function clearCartApi(token: string): Promise<Cart> {
  return apiFetch("/api/cart", token, { method: "DELETE" });
}

export async function listOrdersApi(token: string): Promise<Order[]> {
  return apiFetch("/api/orders", token);
}

export async function cancelOrderApi(token: string, orderId: string): Promise<Order> {
  return apiFetch(`/api/orders/${orderId}/cancel`, token, { method: "POST" });
}

async function consumeSSEStream(
  res: Response,
  onEvent: (ev: SSEEvent) => void
): Promise<void> {
  if (!res.body) return;
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const blocks = buffer.split("\n\n");
    buffer = blocks.pop() ?? "";

    for (const block of blocks) {
      let eventName = "message";
      let dataRaw = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event: ")) {
          eventName = line.slice(7).trim();
        } else if (line.startsWith("data: ")) {
          dataRaw += line.slice(6).trim();
        }
      }
      if (dataRaw) {
        try {
          onEvent({ event: eventName, data: JSON.parse(dataRaw) });
        } catch {
          // ignore malformed chunk
        }
      }
    }
  }
}

export async function streamAgentChat(
  token: string,
  payload: { message: string; session_id?: string | null },
  onEvent: (ev: SSEEvent) => void
): Promise<void> {
  const res = await fetch(`${API_BASE_URL}/api/agent/chat`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw new Error(`Chat request failed (${res.status})`);
  }
  await consumeSSEStream(res, onEvent);
}

export async function streamOrderStatus(
  token: string,
  orderId: string,
  onEvent: (ev: SSEEvent) => void,
  signal?: AbortSignal
): Promise<void> {
  const res = await fetch(`${API_BASE_URL}/api/orders/${orderId}/stream`, {
    method: "GET",
    headers: {
      Authorization: `Bearer ${token}`,
    },
    signal,
  });
  if (!res.ok) {
    throw new Error(`Order stream failed (${res.status})`);
  }
  await consumeSSEStream(res, onEvent);
}
