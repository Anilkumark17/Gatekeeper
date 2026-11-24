import { isOverdueBook } from "./loans.mjs";

export function overdueBooks(loans) {
  return loans.filter(isOverdueBook).map((loan) => loan.title);
}
