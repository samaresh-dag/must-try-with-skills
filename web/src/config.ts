// Both are meant to be public: this key only lets a visitor call what the database opens to everyone.
// The environment variables point the page at another database while developing. Vite puts them into
// the public page, so never give it a secret.
const env = import.meta.env ?? {}; // Node, which runs the tests, has none

export const API_URL: string = env.VITE_API_URL ?? "https://gbkfkxmvyywinndngwsw.supabase.co/rest/v1";
export const PUBLISHABLE_KEY: string =
  env.VITE_PUBLISHABLE_KEY ?? "sb_publishable_vyz_cZi750VvJitilVGg6g_8_a8odPT";

// The suburb's point in OpenStreetMap, looked up on 2027-01-02.
export const WHITEFIELD = { latitude: 12.9696, longitude: 77.7497 };
