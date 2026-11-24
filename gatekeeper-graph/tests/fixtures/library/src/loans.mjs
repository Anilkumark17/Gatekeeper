export function isOverdueBook(loan) {
  return loan.daysLate > 0 && !loan.returned;
}
