import { parcelWeightKg } from "./weights.mjs";

export function shippingPrice(parcel) {
  return parcelWeightKg(parcel.grams) > 2 ? 12 : 5;
}
