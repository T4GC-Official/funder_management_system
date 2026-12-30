// Copyright (c) 2025, Tech4Good Community and contributors
// For license information, please see license.txt

// The rules of a lead are on the server (organisation_lead.py), so they hold for the API and
// Data Import too. This script shows the stage path, the history and the donor, and asks
// before a save that makes or renews a donor. The colours of the stages come from
// organisation_lead_list.js, which Frappe loads together with this form.

const METHODS =
	"funder_management_system.donor_acquisition_management.doctype.organisation_lead.organisation_lead";

const NEW = "New Lead";
const CONFIRMED = "Confirmed Lead";
const OPEN_STAGES = [NEW, "Warm Lead", "Hot Lead", CONFIRMED];
const CLOSED_STAGES = ["Cold Lead", "Dropped Lead"];
const DONOR_COLOURS = { "New Donor": "blue", "Renewed Donor": "green", Dropped: "red" };

frappe.ui.form.on("Organisation Lead", {
	setup(frm) {
		// The server refuses a contact of another organisation; the picker does not offer one.
		frm.set_query("organisation_poc_name", "assigned_poc", () => ({
			filters: { organisation: frm.doc.organisation_id || "" },
		}));
	},

	onload(frm) {
		if (!frm.is_new()) return;
		addComplianceChecklist(frm);
		setCurrentYear(frm);
	},

	refresh(frm) {
		rememberSavedStage(frm);
		shortenTextBoxes(frm);
		limitStages(frm);
		describeStage(frm);
		renderStagePath(frm);
		renderHistory(frm);
		renderDonor(frm);
	},

	lead_stage(frm) {
		describeStage(frm);
		renderStagePath(frm);
	},

	organisation_id(frm) {
		if (!frm.doc.organisation_id) frm.refresh_field("website_url");
	},

	validate(frm) {
		return askBeforeSaving(frm);
	},
});

// Frappe opens a text box at 150px. Three lines are enough to start with, and the box can
// still be dragged taller, which a height in the stylesheet would not allow.
function shortenTextBoxes(frm) {
	if (frm.fms_text_boxes_shortened) return;
	frm.fms_text_boxes_shortened = true;
	["disposition_note", "purpose_of_funding"].forEach((fieldname) => {
		const $input = frm.fields_dict[fieldname] && frm.fields_dict[fieldname].$input;
		if ($input) $input.css("height", "72px");
	});
}

// The stage each lead is stored with, by the name of the lead: one form serves every lead
// that is opened, and a lead left with unsaved changes comes back as it was left.
function rememberSavedStage(frm) {
	frm.fms_saved_stages = frm.fms_saved_stages || {};
	if (!frm.is_new() && !frm.is_dirty()) {
		frm.fms_saved_stages[frm.doc.name] = frm.doc.lead_stage;
	}
}

// Null for a new lead; undefined when this form has not seen the lead as it is stored.
function savedStage(frm) {
	if (frm.is_new()) return null;
	return (frm.fms_saved_stages || {})[frm.doc.name];
}

// ---------- A new lead ----------

function addComplianceChecklist(frm) {
	// limit 0 = every item. The default would stop at 20 and leave the rest out.
	frappe.db
		.get_list("Compliance Checklist", { fields: ["compliance_name"], limit: 0 })
		.then((items) => {
			if (!frm.is_new() || (frm.doc.compliance_checklist || []).length) return;
			items.forEach((item) => {
				frm.add_child("compliance_checklist", { compliance_name: item.compliance_name });
			});
			frm.refresh_field("compliance_checklist");
		});
}

function setCurrentYear(frm) {
	if (frm.doc.financial_year_of_reachout) return;
	frappe.xcall(`${METHODS}.default_financial_year`).then((year) => {
		if (year && frm.is_new() && !frm.doc.financial_year_of_reachout) {
			frm.set_value("financial_year_of_reachout", year);
		}
	});
}

// ---------- The stage ----------

const escape = (value) => frappe.utils.escape_html(value == null ? "" : String(value));
const stageLabel = (stage) => frappe.fms.lead_stage_label(stage);
const pill = (label, colour) =>
	`<span class="indicator-pill no-indicator-dot whitespace-nowrap ${colour}">${escape(
		label
	)}</span>`;

// A lead that has moved on does not go back to New Lead; the server refuses it as well.
function limitStages(frm) {
	const saved = savedStage(frm);
	const moved_on = saved && saved !== NEW;
	const stages = [...OPEN_STAGES, ...CLOSED_STAGES].filter((stage) => !moved_on || stage !== NEW);
	frm.set_df_property("lead_stage", "options", stages);
}

function describeStage(frm) {
	const descriptions = {
		"New Lead": __("No outreach has happened to the lead for the current financial year."),
		"Warm Lead": __(
			"Exploration call or some reach out done for the financial year. Lead seems interested to proceed further."
		),
		"Hot Lead": __(
			"The proposal deck has been shared with the lead for the financial year. High probability of lead conversion."
		),
		"Confirmed Lead": __("The lead has accepted the proposal and the MoU is signed."),
		"Cold Lead": __("Lead did not respond/Lead stopped responding"),
		"Dropped Lead": __("Lead followups dropped from either side"),
	};
	frm.set_df_property(
		"lead_stage",
		"description",
		descriptions[frm.doc.lead_stage] || __("Select a lead stage to see details.")
	);
}

// The day a stage was first reached, from the history the server keeps.
function reachedOn(frm, stage) {
	const line = (frm.doc.table_lead_history || []).find((row) => row.lead_stage === stage);
	return line && line.date ? frappe.datetime.str_to_user(line.date, false, true) : "";
}

function renderStagePath(frm) {
	const field = frm.fields_dict.stage_path;
	if (!field) return;

	const current = frm.doc.lead_stage;
	const position = OPEN_STAGES.indexOf(current);

	const steps = OPEN_STAGES.map((stage, index) => {
		const date = reachedOn(frm, stage);
		const is_current = stage === current;
		const reached = Boolean(date) || is_current;

		let when = date;
		if (!when && is_current) when = __("On save");
		else if (!when) when = position > index ? __("Skipped") : __("Not yet");

		return `
			<div class="fms-lead-step ${reached ? "is-reached" : ""} ${is_current ? "is-current" : ""}">
				<div class="fms-lead-step-bar"></div>
				<div class="fms-lead-step-name">${escape(stageLabel(stage))}</div>
				<div class="fms-lead-step-date">${escape(when)}</div>
			</div>`;
	}).join("");

	// The stage a lead was closed as is shown in its colour; the other is an outline.
	const closed = CLOSED_STAGES.map((stage) =>
		stage === current
			? pill(stageLabel(stage), frappe.fms.lead_stage_colour(stage))
			: `<span class="fms-lead-closed-chip">${escape(stageLabel(stage))}</span>`
	).join("");

	field.$wrapper.html(`
		<div class="fms-lead-path">
			<div class="fms-lead-steps">${steps}</div>
			<div class="fms-lead-closed">
				<div class="fms-lead-closed-label">${__("Or closed as")}</div>
				<div class="fms-lead-closed-chips">${closed}</div>
			</div>
		</div>`);
}

// ---------- The history ----------

// A note is plain text. One written before this form may hold markup: it is read as text,
// in a document of its own, so nothing in it is run or loaded.
function noteText(note) {
	if (!note || !String(note).includes("<")) return note || "";
	return new DOMParser().parseFromString(String(note), "text/html").body.textContent || "";
}

function renderHistory(frm) {
	const field = frm.fields_dict.lead_history_view;
	if (!field) return;

	const lines = [...(frm.doc.table_lead_history || [])].reverse();
	const entries = lines
		.map((line) => {
			const about = [line.lead_category, line.financial_year].filter(Boolean).join(" · ");
			const note = noteText(line.note).trim();
			return `
				<div class="fms-lead-entry">
					<div class="fms-lead-entry-top">
						${pill(stageLabel(line.lead_stage), frappe.fms.lead_stage_colour(line.lead_stage))}
						<span class="fms-lead-entry-date">${escape(
							frappe.datetime.str_to_user(line.date)
						)}</span>
					</div>
					${about ? `<div class="fms-lead-entry-about">${escape(about)}</div>` : ""}
					${note ? `<div class="fms-lead-entry-note">${escape(note)}</div>` : ""}
				</div>`;
		})
		.join("");

	const body = entries
		? `${entries}<div class="fms-lead-card-foot">${__(
				"Written by the system when the lead is saved, with the full note. It cannot be edited."
		  )}</div>`
		: `<div class="fms-lead-card-text">${__(
				"Nothing yet. The first line is written when the lead is saved."
		  )}</div>`;

	field.$wrapper.html(`
		<div class="fms-lead-card">
			<div class="fms-lead-card-head">${__("Lead history")}</div>
			${body}
		</div>`);
}

// ---------- The donor ----------

function donorOutcome(frm) {
	return frappe.xcall(`${METHODS}.donor_outcome`, {
		organisation: frm.doc.organisation_id,
		lead: frm.is_new() ? null : frm.doc.name,
	});
}

// A confirmed lead shows the donor of its organisation. Any other lead shows no card.
function renderDonor(frm) {
	const field = frm.fields_dict.donor_card;
	if (!field) return;

	if (savedStage(frm) !== CONFIRMED || !frm.doc.organisation_id) {
		field.$wrapper.empty();
		return;
	}

	const lead = frm.doc.name;
	donorOutcome(frm).then((outcome) => {
		if (frm.doc.name !== lead) return;
		field.$wrapper.html(donorCard(frm, outcome));
		field.$wrapper.find("[data-action='open']").on("click", () => {
			frappe.set_route("Form", "Donor", outcome.donor);
		});
		field.$wrapper.find("[data-action='create']").on("click", () => createDonor(frm));
	});
}

function donorCard(frm, outcome) {
	const head = (chip = "") =>
		`<div class="fms-lead-card-head"><span>${__("Donor")}</span>${chip}</div>`;

	// Confirmed before donors were made on the server, so there is none.
	if (!outcome.donor_status) {
		const button =
			frm.perm[0].write && !frm.is_dirty()
				? `<button class="btn btn-default btn-sm" data-action="create">${__(
						"Create donor"
				  )}</button>`
				: "";
		return `
			<div class="fms-lead-card">
				${head()}
				<div class="fms-lead-card-text">${__(
					"This lead is confirmed, but its organisation has no donor record."
				)}</div>
				${button}
			</div>`;
	}

	const origin = outcome.from_this_lead
		? __("Made from this lead on {0}.", [
				escape(frappe.datetime.str_to_user(outcome.created_on, false, true)),
		  ])
		: outcome.first_year
		? __("First confirmed in {0}, from {1}.", [
				escape(outcome.first_year),
				escape(outcome.first_lead),
		  ])
		: __("First confirmed from {0}.", [escape(outcome.first_lead)]);

	const button = frappe.model.can_read("Donor")
		? `<button class="btn btn-default btn-sm" data-action="open">${__("Open donor")}</button>`
		: "";

	return `
		<div class="fms-lead-card">
			${head(pill(outcome.donor_status, DONOR_COLOURS[outcome.donor_status] || "gray"))}
			<div class="fms-lead-donor-name">${escape(outcome.donor)}</div>
			<div class="fms-lead-card-text">${origin}</div>
			${button}
		</div>`;
}

function createDonor(frm) {
	frappe
		.xcall(`${METHODS}.create_donor_from_lead`, { lead_name: frm.doc.name })
		.then((result) => {
			frappe.show_alert({
				message:
					result.status === "success"
						? __("Donor {0} created.", [escape(result.donor)])
						: __("Donor {0} already exists.", [escape(result.donor)]),
				indicator: "green",
			});
			frm.reload_doc();
		});
}

// ---------- The question at Save ----------

// Saving a lead as Confirmed makes or renews a donor, and moving a confirmed lead away leaves
// a donor behind. Both are asked about once, here, before anything is stored. Answering no
// stops the save and keeps every other change on the form.
function askBeforeSaving(frm) {
	const stage = frm.doc.lead_stage;
	const remembered = savedStage(frm);
	// Neither the stage on the form nor the one last seen stored is Confirmed: nothing to ask.
	// A lead not seen as stored is checked with the server like any other.
	const may_matter = stage === CONFIRMED || remembered === CONFIRMED || remembered === undefined;
	if (!may_matter || !frm.doc.organisation_id) return undefined;

	// A form that Frappe will refuse for a missing field is not asked about first.
	const incomplete = frm.meta.fields.some(
		(df) => df.reqd && !frappe.model.has_value(frm.doctype, frm.docname, df.fieldname)
	);
	if (incomplete) return undefined;

	return donorOutcome(frm)
		.then((outcome) => {
			// The server says what the lead is stored as now: that is what the save changes.
			const stored = outcome.stored_stage || null;
			if (stage === CONFIRMED && stored !== CONFIRMED) return confirmQuestion(frm, outcome);
			if (stored === CONFIRMED && stage !== CONFIRMED) return leaveQuestion(frm, outcome);
			return null;
		})
		.then((question) => {
			if (!question) return undefined;
			return ask(question).then((yes) => {
				if (yes) return;
				frappe.validated = false;
				if (question.on_no) question.on_no();
			});
		})
		.catch(() => {
			// The question could not be prepared. The save goes on: the server decides.
		});
}

function confirmQuestion(frm, outcome) {
	const organisation = frm.doc.lead_name || outcome.donor;
	const contacts = (frm.doc.assigned_poc || []).map((row) => row.organisation_poc_name);

	if (outcome.action === "create") {
		return {
			title: __("Confirm this lead?"),
			text: __("Saving this lead as Confirmed makes {0} a donor.", [bold(organisation)]),
			details: [
				[__("Donor record"), organisation],
				[__("Donor status"), __("New Donor")],
				[
					__("Contacts copied"),
					contacts.length ? `${contacts.length} · ${contacts.join(", ")}` : __("None"),
				],
				[__("Engagement checklist"), __("Added to the donor")],
			],
			note: __("The lead and the donor are saved together. If either cannot be saved, neither is."),
			yes: __("Confirm lead and create donor"),
			no: __("Not yet"),
		};
	}

	if (outcome.action === "renew") {
		const first = [outcome.first_year, outcome.first_lead].filter(Boolean).join(" · ");
		return {
			title: __("Confirm this lead?"),
			text: __(
				"{0} is already a donor. Saving this lead as Confirmed renews that donor. No second donor is made.",
				[bold(outcome.donor)]
			),
			details: [
				[__("Donor record"), outcome.donor],
				[__("Donor status"), `${outcome.donor_status} → ${__("Renewed Donor")}`],
				[__("First confirmed"), first],
				[__("Contacts"), __("Left as they are")],
			],
			note: __(
				"The donor is found through the organisation, so this also holds after the organisation is renamed."
			),
			yes: __("Confirm lead and renew donor"),
			no: __("Not yet"),
		};
	}

	// The donor was made from this lead, or is renewed already: confirming changes nothing.
	return null;
}

function leaveQuestion(frm, outcome) {
	if (!outcome.donor_status) return null;

	const stage = stageLabel(frm.doc.lead_stage);
	return {
		title: __("Move a confirmed lead?"),
		text: __("{0} has a donor record. Moving this lead to {1} does not change the donor.", [
			bold(frm.doc.lead_name || outcome.donor),
			escape(stage),
		]),
		details: [
			[__("Donor record"), outcome.donor],
			[__("Donor status"), __("{0} · stays as it is", [outcome.donor_status])],
		],
		note: __("To end the relationship, set the status to Dropped on the donor record."),
		yes: __("Move to {0}", [stage]),
		no: __("Keep as Confirmed"),
		on_no: () => frm.set_value("lead_stage", CONFIRMED),
	};
}

const bold = (value) => `<b>${escape(value)}</b>`;

// Resolves to true for the primary button and false for anything else, closing included.
function ask(question) {
	return new Promise((resolve) => {
		let yes = false;
		const dialog = new frappe.ui.Dialog({
			title: question.title,
			primary_action_label: question.yes,
			primary_action() {
				yes = true;
				dialog.hide();
			},
			secondary_action_label: question.no,
			secondary_action() {
				dialog.hide();
			},
			on_hide() {
				resolve(yes);
			},
		});

		const details = question.details
			.map(
				([label, value]) => `
					<div class="fms-lead-ask-item">
						<div class="fms-lead-ask-label">${escape(label)}</div>
						<div class="fms-lead-ask-value">${escape(value)}</div>
					</div>`
			)
			.join("");

		dialog.$wrapper.addClass("fms-lead-ask");
		dialog.$body.append(`
			<p class="fms-lead-ask-text">${question.text}</p>
			<div class="fms-lead-ask-details">${details}</div>
			${question.note ? `<p class="fms-lead-ask-note">${escape(question.note)}</p>` : ""}`);
		dialog.show();
	});
}
