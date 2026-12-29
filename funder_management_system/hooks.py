app_name = "Fundraising Management System"
app_title = "FMS"
app_publisher = "Tech4Good Community"
app_description = "A comprehensive fundraising management system for NGOs and nonprofits."
app_email = "hello@tech4goodcommunity.com"
app_license = "mit"
app_logo_url = "https://static.wixstatic.com/media/7dc063_4079a88b01c54ab1a2a5cb6580e028a7~mv2.png/v1/fill/w_180,h_188,al_c,q_85,usm_0.66_1.00_0.01,enc_avif,quality_auto/T4G_Website_Logo_edited.png"


# Apps
# ------------------

# required_apps = []

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "funder_management_system",
# 		"logo": "/assets/funder_management_system/logo.png",
# 		"title": "Funder Management System",
# 		"route": "/funder_management_system",
# 		"has_permission": "funder_management_system.api.permission.has_app_permission"
# 	}
# ]

fixtures = [
	{"dt": "Thematic Area"},
	{"dt": "Category"},
	{"dt": "Source of Connection"},
	{"dt": "Compliance Checklist"},
	{"dt": "Engagement Checklist Master"},
]
# Includes in <head>
# ------------------

# include js, css files in header of desk.html
app_include_js = [
	"/assets/funder_management_system/js/custom_toolbar.js",
	"/assets/funder_management_system/js/fms_user_extension.js",
	"/assets/funder_management_system/js/fms_role_extension.js",
	"/assets/funder_management_system/js/form_timeline_extension.js",
	"/assets/funder_management_system/js/fms_reports.js",
]
# app_include_css = "/assets/funder_management_system/css/funder_management_system.css"
# app_include_js = "/assets/funder_management_system/js/funder_management_system.js"

# include js, css files in header of web template
# web_include_css = "/assets/funder_management_system/css/funder_management_system.css"
# web_include_js = "/assets/funder_management_system/js/funder_management_system.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "funder_management_system/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}
# The three dashboards share one script. It is appended to each page's own script.
page_js = {
	"fundraising-dashboard": "public/js/fms_dashboard_page.js",
	"cashflow-dashboard": "public/js/fms_dashboard_page.js",
	"donor-acquisition-ma": "public/js/fms_dashboard_page.js",
}

# include js in doctype views
doctype_list_js = {
	"Expense Item": "public/js/expense_item_list.js",
	"Report": "public/js/report_list.js",
	"Dashboard List": "public/js/dashboard_listview.js",
}

doctype_js = {
	"ToDo": "public/js/custom_todo_script.js",
}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "funder_management_system/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "funder_management_system.utils.jinja_methods",
# 	"filters": "funder_management_system.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = ["funder_management_system.utils.enable_developer_mode"]
after_install = [
	"funder_management_system.utils.create_financial_year",
	"funder_management_system.utils.update_settings",
]
after_migrate = [
	"funder_management_system.utils.update_settings",
	"funder_management_system.role_custom_field.add_custom_fields",
	"funder_management_system.setup_module_role_permissions.setup_module_specific_roles",
	"funder_management_system.utils.delete_web_from",
	"funder_management_system.setup_module_role_permissions.add_dashboard_list_entries",
]
# Uninstallation
# ------------

# before_uninstall = "funder_management_system.uninstall.before_uninstall"
# after_uninstall = "funder_management_system.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "funder_management_system.utils.before_app_install"
# after_app_install = "funder_management_system.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "funder_management_system.utils.before_app_uninstall"
# after_app_uninstall = "funder_management_system.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "funder_management_system.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

permission_query_conditions = {
	"Report": "funder_management_system.report_permission.get_permission_query_conditions",
	"Page": "funder_management_system.page_list_view_permissions.get_permission_query_conditions",
}

# has_permission = {
#     "Report": "funder_management_system.report_permission.has_permission",
#     "Page": "funder_management_system.page_list_view_permissions.has_permission",
# }
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# DocType Class
# ---------------
# Override standard doctype classes

# override_doctype_class = {
# 	"ToDo": "custom_app.overrides.CustomToDo"
# }

# Document Events
# ---------------
# Hook on document methods and events
doc_events = {
	"User": {
		"after_insert": "funder_management_system.utils.set_default_workspace",
		"before_save": [
			"funder_management_system.utils.validate_fundraising_admin",
			"funder_management_system.utils.limit_maximum_users",
		],
	},
	"File": {
		"before_save": "funder_management_system.utils.limit_storage_quota",
	},
}


# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------

# to-do change the all to daily for funder_management_system.task.daily.grant_agreement_daily

scheduler_events = {
	"all": [
		"funder_management_system.task.daily.grant_agreement_daily",
	],
	"daily": [
		"funder_management_system.task.daily.donor_daily",
		# Sends reminders, so it must run once a day and not on every scheduler tick.
		"funder_management_system.task.daily.organisation_toolkit_daily",
	],
}
# 	"hourly": [
# 		"funder_management_system.tasks.hourly"
# 	],
# 	"weekly": [
# 		"funder_management_system.tasks.weekly"
# 	],
# 	"monthly": [
# 		"funder_management_system.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "funder_management_system.install.before_tests"

# Overriding Methods
# ------------------------------
#
override_whitelisted_methods = {
	"frappe.core.doctype.user.user.get_all_roles": "funder_management_system.utils.get_all_roles",
}
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "funder_management_system.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------

# before_request = [
#     "funder_management_system.api.site_expiration.check_and_handle_expiration"
# ]


# after_request = ["funder_management_system.utils.after_request"]

# Job Events
# ----------
# before_job = ["funder_management_system.utils.before_job"]
# after_job = ["funder_management_system.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"funder_management_system.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

add_to_apps_screen = [
	{
		"name": "fms",
		"logo": "https://static.wixstatic.com/media/7dc063_4079a88b01c54ab1a2a5cb6580e028a7~mv2.png/v1/fill/w_180,h_188,al_c,q_85,usm_0.66_1.00_0.01,enc_avif,quality_auto/T4G_Website_Logo_edited.png",
		"title": "FMS",
		"route": "/app/main-workspace",
	}
]

# A Tally Import only records which Expense Items it created. That must not stop
# somebody from deleting an Expense Item or a Utilisation Record.
ignore_links_on_delete = ["Tally Import", "Tally Import Row", "Tally Sent Voucher"]
