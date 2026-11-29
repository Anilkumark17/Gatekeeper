# Task 8: Exchange Requests as Linked Return and Replacement Order

We want to allow customers to request an exchange for a returned item instead of a straight refund.

Key requirements:
- An exchange request creates a return request for the returned item linked to a new replacement order for the desired replacement product.
- The replacement order must reserve/consume inventory for the replacement item.
- Price differences between original item net value and replacement item price must be calculated: if the replacement costs more, a balance is due; if it costs less, a partial refund is issued.
