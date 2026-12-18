# Copyright (c) 2015, Frappe Technologies Pvt. Ltd. and Contributors
# License: MIT. See LICENSE


import frappe
import frappe.defaults
from frappe import _
from frappe.core.doctype.doctype.doctype import (
	clear_permissions_cache,
	validate_permissions_for_doctype,
)
from frappe.exceptions import DoesNotExistError
from frappe.modules.import_file import get_file_path, read_doc_from_file
from frappe.permissions import (
	AUTOMATIC_ROLES,
	copy_perms,
	get_all_perms,
	get_linked_doctypes,
	reset_perms,
	update_permission_property,
)
from frappe.utils.user import get_users_with_role as _get_user_with_role

not_allowed_in_permission_manager = ["DocType", "Patch Log", "Module Def", "Transaction Log"]

# Roles this page manages besides the ones the current user created themselves.
FMS_MANAGED_ROLES = [
	"Fundraising Admin",
	"Budget Planner",
	"Budget Allocation Full Access",
	"Budget Allocation View Access",
	"Donor Acquisition Full Access",
	"Donor Acquisition View Access",
	"Donor Engagement Full Access",
	"Donor Engagement View Access",
	"Utilisation Module Full Access",
	"Utilisation Module View Access",
	"Org Toolkit Full Access",
	"Org Toolkit View Access",
	"To Do Access",
	"Budget Plan Report Access",
	"Budget vs Utilisation Report Access",
	"Donation vs Utilisation Report Access",
	"Cashflow Dashboard Access",
	"Fundraising Dashboard Access",
	"Donor Acquisition Dashboard Access",
]


def get_allowed_roles():
	"""Roles the current user may manage here: the FMS roles and roles they created.

	Only roles that actually exist and are enabled are returned.
	"""
	own_roles = frappe.get_all("Role", filters={"owner": frappe.session.user, "disabled": 0}, pluck="name")
	candidates = list(dict.fromkeys(FMS_MANAGED_ROLES + own_roles))
	return frappe.get_all("Role", filters={"name": ["in", candidates], "disabled": 0}, pluck="name")


def validate_role(role):
	"""The page only offers certain roles; refuse any other role sent straight to the server."""
	if frappe.session.user == "Administrator":
		return
	if role not in get_allowed_roles():
		frappe.throw(
			_("You are not allowed to manage permissions for the role {0}").format(frappe.bold(role)),
			frappe.PermissionError,
		)


def get_manageable_doctypes():
	"""Doctypes whose permissions can be managed on this page: this app's own documents.

	This is what the page's document picker offers. Framework doctypes such as User,
	Role or the permission rules themselves are left out: rights on those would let an
	admin lift every other limit this page applies.
	"""
	app_modules = frappe.get_all("Module Def", filters={"app_name": "funder_management_system"}, pluck="name")
	return frappe.get_all(
		"DocType",
		filters={
			"istable": 0,
			"issingle": 0,
			"module": ["in", app_modules],
			"name": ["not in", [*not_allowed_in_permission_manager, "User Creation"]],
		},
		pluck="name",
	)


def validate_doctype(doctype):
	"""Refuse a doctype the page does not offer when it is sent straight to the server."""
	if frappe.session.user == "Administrator":
		return
	if doctype not in get_manageable_doctypes():
		frappe.throw(
			_("Permissions for {0} cannot be managed here").format(frappe.bold(doctype)),
			frappe.PermissionError,
		)


@frappe.whitelist()
def get_roles_and_doctypes():
	frappe.only_for("Fundraising Admin")

	# Doctypes that can be assigned
	doctypes = get_manageable_doctypes()

	# The FMS roles plus custom roles created by the current user
	roles = get_allowed_roles()

	doctypes_list = [{"label": _(d), "value": d} for d in doctypes]
	roles_list = [{"label": _(r), "value": r} for r in roles]

	return {
		"doctypes": sorted(doctypes_list, key=lambda d: d["label"].casefold()),
		"roles": sorted(roles_list, key=lambda r: r["label"].casefold()),
	}


@frappe.whitelist()
def get_fms_roles(
	doctype: str,
	txt: str | None,
	searchfield: str | None,
	start: int,
	page_len: int,
	filters: dict | list | str | None,
):
	frappe.only_for("Fundraising Admin")

	all_roles = get_allowed_roles()
	filtered = [r for r in all_roles if txt.lower() in r.lower()] if txt else all_roles

	return [[r, r] for r in sorted(filtered)[start : start + page_len]]


@frappe.whitelist()
def get_permissions(doctype: str | None = None, role: str | None = None):
	frappe.only_for("Fundraising Admin")

	if role:
		validate_role(role)
		out = get_all_perms(role)
		if doctype:
			out = [p for p in out if p.parent == doctype]
		elif frappe.session.user != "Administrator":
			# Only the rules that can be changed here are listed.
			manageable = get_manageable_doctypes()
			out = [p for p in out if p.parent in manageable]

	else:
		validate_doctype(doctype)
		filters = {"parent": doctype}

		# Allow the FMS roles and the roles the user created
		if frappe.session.user != "Administrator":
			filters["role"] = ["in", get_allowed_roles()]

		out = frappe.get_all("Custom DocPerm", fields="*", filters=filters, order_by="permlevel")

		if not out:
			out = frappe.get_all("DocPerm", fields="*", filters=filters, order_by="permlevel")

	# Attach metadata
	linked_doctypes = {}
	for d in out:
		if d.parent not in linked_doctypes:
			try:
				linked_doctypes[d.parent] = get_linked_doctypes(d.parent)
			except DoesNotExistError:
				frappe.clear_last_message()
				continue

		d.linked_doctypes = linked_doctypes[d.parent]
		if meta := frappe.get_meta(d.parent):
			d.is_submittable = meta.is_submittable
			d.in_create = meta.in_create

	return out


@frappe.whitelist()
def add(parent: str, role: str, permlevel: int | str):
	frappe.only_for("Fundraising Admin")
	validate_doctype(parent)
	validate_role(role)
	add_permission(parent, role, permlevel, ignore_permissions=True)


@frappe.whitelist()
def update(
	doctype: str,
	role: str,
	permlevel: int,
	ptype: str,
	value: str | int | None = None,
	if_owner: str | int = 0,
) -> str | None:
	"""Update role permission params.

	Args:
	        doctype (str): Name of the DocType to update params for
	        role (str): Role to be updated for, eg "Website Manager".
	        permlevel (int): perm level the provided rule applies to
	        ptype (str): permission type, example "read", "delete", etc.
	        value (None, optional): value for ptype, None indicates False

	Return:
	        str: Refresh flag if permission is updated successfully
	"""

	def clear_cache():
		frappe.clear_cache(doctype=doctype)

	frappe.only_for("Fundraising Admin")
	validate_doctype(doctype)
	validate_role(role)

	if ptype == "report" and value == "1" and if_owner == "1":
		frappe.throw(_("Cannot set 'Report' permission if 'Only If Creator' permission is set"))

	out = update_permission_property(doctype, role, permlevel, ptype, value, if_owner=if_owner)

	if ptype == "if_owner" and value == "1":
		update_permission_property(doctype, role, permlevel, "report", "0", if_owner=value)

	frappe.db.after_commit.add(clear_cache)

	return "refresh" if out else None


@frappe.whitelist()
def remove(doctype: str, role: str, permlevel: int | str, if_owner: str | int = 0):
	frappe.only_for("Fundraising Admin")
	validate_doctype(doctype)
	validate_role(role)
	setup_custom_perms(doctype)
	custom_docperms = frappe.db.get_values(
		"Custom DocPerm", {"parent": doctype, "role": role, "permlevel": permlevel, "if_owner": if_owner}
	)
	for name in custom_docperms:
		frappe.delete_doc("Custom DocPerm", name, ignore_permissions=True, force=True)

	if not frappe.get_all("Custom DocPerm", {"parent": doctype}):
		frappe.throw(_("There must be atleast one permission rule."), title=_("Cannot Remove"))

	validate_permissions_for_doctype(doctype, for_remove=True, alert=True)


@frappe.whitelist()
def reset(doctype: str):
	frappe.only_for("Fundraising Admin")
	validate_doctype(doctype)
	reset_perms(doctype)
	clear_permissions_cache(doctype)


@frappe.whitelist()
def get_users_with_role(role: str):
	frappe.only_for("Fundraising Admin")
	validate_role(role)
	return _get_user_with_role(role)


@frappe.whitelist()
def get_standard_permissions(doctype: str):
	frappe.only_for("Fundraising Admin")
	validate_doctype(doctype)
	meta = frappe.get_meta(doctype)
	if meta.custom:
		doc = frappe.get_doc("DocType", doctype)
		return [p.as_dict() for p in doc.permissions]
	else:
		# also used to setup permissions via patch
		path = get_file_path(meta.module, "DocType", doctype)
		return read_doc_from_file(path).get("permissions")


def setup_custom_perms(parent):
	"""if custom permssions are not setup for the current doctype, set them up"""
	if not frappe.db.exists("Custom DocPerm", dict(parent=parent)):
		copy_perms(parent)
		return True


def add_permission(doctype, role, permlevel=0, ptype=None, ignore_permissions=True):
	"""Add a new permission rule to the given doctype
	for the given Role and Permission Level."""

	from frappe.core.doctype.doctype.doctype import validate_permissions_for_doctype

	setup_custom_perms(doctype)

	existing = frappe.db.exists(
		"Custom DocPerm", {"parent": doctype, "role": role, "permlevel": permlevel, "if_owner": 0}
	)

	if existing:
		frappe.msgprint(
			_("Permission already exists for role '{0}' on doctype '{1}' at permlevel {2}").format(
				role, doctype, permlevel
			),
			alert=True,
		)
		return

	if not ptype:
		ptype = "read"

	custom_docperm = frappe.get_doc(
		{
			"doctype": "Custom DocPerm",
			"__islocal": 1,
			"parent": doctype,
			"parenttype": "DocType",
			"parentfield": "permissions",
			"role": role,
			"permlevel": permlevel,
			ptype: 1,
		}
	)

	custom_docperm.insert(ignore_permissions=ignore_permissions)

	validate_permissions_for_doctype(doctype)

	frappe.msgprint(
		_("Added '{0}' permission for role '{1}' on doctype '{2}' at permlevel {3}").format(
			ptype, role, doctype, permlevel
		),
		alert=True,
	)

	return custom_docperm.name
