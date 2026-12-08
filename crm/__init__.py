"""CRM interaction write path (order 2817).

Package layout:
  crm.validation.interaction  pure cleaning / consistency rules, no framework, no ORM
  crm.service                 single and bulk write paths that call the rules
  crm.app                     FastAPI wiring (thin adapter, error envelope)
"""

__version__ = "1.0.0"
