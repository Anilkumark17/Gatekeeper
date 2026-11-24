import { FREE_OVER } from "./policy.mjs";
import { shippingPrice } from "./shipping.mjs";

export function orderShipping(total, parcel) {
  return total >= FREE_OVER ? 0 : shippingPrice(parcel);
}
