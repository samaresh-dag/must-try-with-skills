// What nearest_spots() returns for each Spot. NULL in the database means unknown, and stays null here.

export type Place = { latitude: number; longitude: number };

export type Spot = Place & {
  name: string;
  area: string | null;
  metres: number;
  dishes: string[];
  fame_label: "famous" | "hidden_gem" | null;
  value_label: "best_value" | "pricey" | null;
  price_inr: number | null;
  price_kind: "dish" | "per_person" | "for_two" | null;
  vouchers: number;
  source_types: ("web" | "private_message")[];
  last_vouched_on: string | null;
};
