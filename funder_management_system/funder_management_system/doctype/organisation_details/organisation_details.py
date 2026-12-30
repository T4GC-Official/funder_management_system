# Copyright (c) 2025, Tech4Good Community and contributors
# For license information, please see license.txt

import re

from frappe.model.document import Document

# A website typed without its scheme: a host that ends in a domain of two or more letters, then
# an optional port and path. Anything else ("N.A", "1.5") is left as typed, for Frappe to accept
# or refuse as it does for every URL.
BARE_WEB_ADDRESS = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}(:\d+)?([/?#]\S*)?$", re.IGNORECASE)


class OrganisationDetails(Document):
	def validate(self):
		self.website_url = with_scheme(self.website_url)


def with_scheme(address: str | None) -> str | None:
	"""Return a website address with https:// in front if it was typed without a scheme.

	Frappe refuses a URL without a scheme, and it checks after validate, so the address is
	completed here, also for an organisation that is saved without the form.
	"""
	if not address:
		return address

	address = address.strip()
	bare = address.removeprefix("//")
	return f"https://{bare}" if BARE_WEB_ADDRESS.match(bare) else address
