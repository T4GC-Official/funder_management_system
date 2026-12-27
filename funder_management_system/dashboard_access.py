"""Who may read the figures behind the FMS dashboards.

Frappe checks a page's roles only when the page itself is opened. The methods that return a
dashboard's figures are whitelisted, so without a check of their own any logged-in user
could call them directly. ``dashboard_method`` gives each of them the rule of its page.
"""

import functools

import frappe
from frappe import _

FUNDRAISING_DASHBOARD = "fundraising-dashboard"
CASHFLOW_DASHBOARD = "cashflow-dashboard"
DONOR_ACQUISITION_DASHBOARD = "donor-acquisition-ma"


def can_open_page(page_name):
	"""True when the user may open the page.

	This is the page's own role list, read the way Frappe reads it when it serves the page,
	so roles added to a page later (also through Role Permission for Page) apply here too.
	"""
	return bool(frappe.get_cached_doc("Page", page_name).is_permitted())


def is_system_manager(*args, **kwargs):
	return "System Manager" in frappe.get_roles()


def dashboard_method(page_name, also_allow=None):
	"""Let a method run only for users who may open ``page_name``.

	``also_allow`` is an extra way in for figures that are also shown outside the page. It is
	called with the method's own arguments and returns True to let the call through.

	Put this directly under ``@frappe.whitelist()`` and above any caching decorator: a cached
	answer must not be handed out before the check.
	"""

	def decorator(function):
		@functools.wraps(function)
		def wrapper(*args, **kwargs):
			if not can_open_page(page_name) and not (also_allow and also_allow(*args, **kwargs)):
				frappe.throw(_("You do not have access to this dashboard."), frappe.PermissionError)
			return function(*args, **kwargs)

		return wrapper

	return decorator
