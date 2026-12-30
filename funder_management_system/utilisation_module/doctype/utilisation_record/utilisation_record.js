// Copyright (c) 2025, Tech4Good Community
// For license information, please see license.txt

// The form is laid out by utilisation_record.css, next to this file: the entry cards and the
// list of expenses on the left, the balances on the right. The sections and fields stay where
// Frappe puts them; this script fills the list, the balance cards and the page header.

frappe.ui.form.on("Utilisation Record", {
    setup(frm) {
        // Frappe puts "Save" back on the button when the form becomes unsaved.
        $(frm.wrapper).on("dirty", () => setTimeout(() => updateHeader(frm)));
    },
    onload(frm) {
        frm.trigger("set_donor_list");
    },
    refresh: function (frm) {
        // The same form shows one record after another.
        if (frm.fms_record !== frm.doc.name) {
            frm.fms_record = frm.doc.name;
            frm.fms_filter = "all";
        }

        // Once the record is saved its name is the page title.
        frm.toggle_display("urn", frm.is_new());
        $(frm.wrapper).toggleClass("fms-ur-view-only", !canEdit(frm));
        hideEntryFromReaders(frm);

        if (!frm.doc.__islocal) {
            frm.add_custom_button(__("View expense items"), () =>
                frappe.set_route("List", "Expense Item", { urn: frm.doc.name })
            );
            frm.trigger("check_if_child_table_is_updated");
        }

        // The table is not shown: renderExpenseList draws the rows. Rows are added with
        // "Add expense" only, and a row can be removed while it is still "New": see
        // before_utilisation_child_table_remove below.
        frm.set_df_property("utilisation_child_table", "cannot_add_rows", true);
        frm.fields_dict.utilisation_child_table.grid.remove_all_rows_button?.addClass("d-none");
        escapeTableText(frm);

        frm.set_df_property("grant_agreement", "only_select", 1);

        setUpReceipt(frm);
        setUpEntry(frm);
        showEditing(frm);
        // The preview of an expense needs to know what the user may do with an Expense Item.
        frappe.model.with_doctype(EXPENSE_ITEM);

        // The balances follow the amount while it is typed, not only once the field is left.
        frm.fields_dict.expenditure.$input
            ?.off("input.fms_balances")
            .on("input.fms_balances", frappe.utils.debounce(() => renderBalances(frm), 200))
            .off("blur.fms_balances")
            .on("blur.fms_balances", () => setTimeout(() => renderBalances(frm), 100));
        renderExpenseList(frm);
        renderBalances(frm);
    },

    // Reloads the form when its expenses changed on the server. While expenses are being
    // created the check waits: after_save runs it once they are all there.
    check_if_child_table_is_updated(frm) {
        if (frm.creating_expenses) return;

        const name = frm.doc.name;
        return frappe.call({
            method: "funder_management_system.utilisation_module.doctype.utilisation_record.utilisation_record.check_if_child_table_is_updated",
            args: { document_name: name }
        }).then(r => {
            if (r.message && frm.doc.name === name && !frm.creating_expenses) frm.reload_doc();
        });
    },
    before_save: function (frm) {
        // An amount still in the entry fields is an expense that was typed but never added.
        // Saving clears those fields, so ask before it is lost.
        if (!frm.doc.expenditure) {
            clearEntryFields(frm);
            return;
        }

        return askAboutPendingExpense(frm).then(choice => {
            if (choice === "add" && !addExpenseRow(frm)) {
                choice = "edit";
            }
            if (choice === "edit") {
                // Frappe checks this after before_save and stops the save.
                frappe.validated = false;
                return;
            }
            clearEntryFields(frm);
        });
    },

    after_save(frm) {
        // Frappe also fires after_save for a save the server refused when the site hides error
        // tracebacks. The form is still unsaved then: creating expenses would be wrong, and the
        // call's own message would replace the reason for the refusal.
        if (frm.is_new() || frm.is_dirty()) return;

        // The screen is covered while the expenses are created, without stopping the browser.
        frm.creating_expenses = true;
        frappe.call({
            method: "funder_management_system.utilisation_module.doctype.expense_item.expense_item.create_utilisation_entries",
            args: { document_name: frm.doc.name },
            freeze: true,
            freeze_message: __("Creating expenses"),
            // Runs whether the call worked or not.
            always() {
                frm.creating_expenses = false;
                frm.trigger("check_if_child_table_is_updated");
            }
        });
    },

    update_child_table(frm) {
        frm.refresh_field("utilisation_child_table");
    },

    // The handlers below clear what depends on the field that changed. While a row is put back
    // into the entry fields to be edited (editExpenseRow) they stand aside: every field is
    // then set from the row.
    donor(frm) {
        frm.set_query("grant_agreement", () =>
            frm.doc.donor ? { filters: { donor: frm.doc.donor } } : {}
        );
        if (frm.fms_filling) return;

        frm.set_value("grant_agreement", null);
        frm.set_value("grant_tranche_name", null);
    },

    grant_agreement(frm) {
        if (frm.fms_filling) return;

        const { grant_agreement, donor } = frm.doc;

        if (grant_agreement && !donor) {
            frm.set_value("grant_agreement", null);
            frm.fields_dict.donor.set_focus();
            return;
        }

        loadTranches(frm);
    },

    grant_tranche_name(frm) {
        if (frm.fms_filling) return;

        loadBalances(frm);
    },

    // The financial year and the quarter of an expense are those of its date. The server works
    // them out the same way (UtilisationRecord.set_period_from_date) and refuses a date outside
    // the year of the budget plan.
    expense_date(frm) {
        if (frm.fms_filling) return;

        const period = getPeriodOfDate(frm.doc.expense_date);
        frm.set_value("quarters", period.quarter);
        if (period.financial_year !== (frm.doc.financial_year || null)) {
            setSelectOptions(frm, "financial_year", [period.financial_year].filter(Boolean));
            frm.set_value("financial_year", period.financial_year);
        }
        renderBalances(frm);
    },

    budget_category(frm) {
        if (frm.fms_filling) return;

        frm.set_value("budget_sub_category", null);
        frm.trigger("set_budget_sub_category");
    },

    budget_sub_category(frm) {
        if (frm.fms_filling) return;

        loadBalances(frm);
    },

    expenditure(frm) {
        renderBalances(frm);
    },

    // A budget plan belongs to one financial year, so a new year means another plan.
    financial_year(frm) {
        if (frm.fms_filling) return;

        frm.set_value("budget", null);
        frm.trigger("set_budget_plan");
    },

    set_budget_plan(frm) {
        return fetchBudgetPlans(frm);
    },

    // Only the lines of the chosen budget plan can be booked against: the server refuses a
    // sub-category the plan has no line for (UtilisationRecord.validate_budget_line).
    set_budget_sub_category(frm) {
        return fetchSubCategories(frm);
    },

    set_donor_list(frm) {
        frappe.db.get_list("Donor", {
            fields: ["donor_name"],
            order_by: "donor_name",
            limit: 0
        }).then(response => {
            const options = response.map(doc => doc.donor_name).join("\n");
            frm.set_df_property("donor", "options", options || "");
        });
    },

    budget(frm) {
        if (frm.fms_filling) return;

        frm.budget_plan_doc = null;
        frm.set_value("budget_category", null);
        setSelectOptions(frm, "budget_category", []);
        renderBalances(frm);
        fetchBudgetPlan(frm);
    },

    after_workflow_action(frm) {
        frm.reload_doc();
    },

    create_expense_record(frm) {
        const problem = getEntryProblem(frm);
        if (problem) {
            frm.fields_dict[problem.field]?.set_focus();
            frappe.throw(problem.message);
        }

        addExpenseRow(frm);
    },

    // Empties the expense that is being typed. The funding source, the date and the budget
    // plan stay, as they do after "Add expense".
    clear_expense(frm) {
        clearTypedExpense(frm);
        frm.fields_dict.budget_category.set_focus();
    }
});

// Only a "New" row can be removed: it has no Expense Item yet. Submitted, amended and cancelled
// rows stay. The server enforces the same rule (UtilisationRecord.keep_recorded_expenses).
frappe.ui.form.on("Expense Item Child Table", {
    before_utilisation_child_table_remove(frm, cdt, cdn) {
        const row = locals[cdt][cdn];
        if (row.utilisation_status === "New") return;

        const message = __("Only expenses with the status New can be removed here. Submitted, amended and cancelled expenses stay on the record. To undo a submitted expense, cancel its Expense Item.");
        // "Delete" asks once for every selected row: explain once, then only refuse.
        const already_explained = frm.remove_refused_timer;
        clearTimeout(frm.remove_refused_timer);
        frm.remove_refused_timer = setTimeout(() => (frm.remove_refused_timer = null), 1500);
        if (already_explained) throw new Error(message);
        frappe.throw(message);
    },

    utilisation_child_table_remove(frm, cdt, cdn) {
        // The row that was being edited is gone: what is in the entry fields was that row.
        if (frm.fms_editing === cdn) clearTypedExpense(frm);
        renderExpenseList(frm);
        renderBalances(frm);
    }
});

// --------------------------
// Helper Functions
// --------------------------

// Everything "Add expense" needs, in the order the fields appear on the form. The financial
// year and the quarter are not here: they come from the expense date.
const ENTRY_FIELDS = [
    "donor", "grant_agreement", "grant_tranche_name",
    "expense_date", "budget", "budget_category", "budget_sub_category",
    "expense_title", "expenditure"
];

// What "Add expense" and "Clear" empty. The funding source, the date and the budget plan stay
// for the next expense.
const TYPED_FIELDS = ["budget_category", "budget_sub_category", "expense_title", "expenditure", "receipt", "notes"];

const canEdit = frm => Boolean(frm.perm?.[0]?.write || (frm.is_new() && frm.perm?.[0]?.create));

// Everything in the entry cards that belongs to adding an expense.
const ENTRY_CARD_FIELDS = [
    ...ENTRY_FIELDS, "financial_year", "quarters", "receipt", "notes",
    "entry_hint", "clear_expense", "create_expense_record"
];

// Someone who can only read the record cannot add an expense, so the entry fields are left
// out. They are hidden one by one and not with their cards: Frappe drops a card with nothing
// to show, and a card that holds a field added through Customize Form stays, with that field.
// A field the site has hidden itself is never shown again from here.
function hideEntryFromReaders(frm) {
    const reader = !canEdit(frm);
    ENTRY_CARD_FIELDS.forEach(fieldname => {
        const df = frm.fields_dict[fieldname]?.df;
        if (!df) return;
        if (reader && !df.hidden) {
            df.fms_hidden_for_reader = 1;
            frm.set_df_property(fieldname, "hidden", 1);
        } else if (!reader && df.fms_hidden_for_reader) {
            df.fms_hidden_for_reader = 0;
            frm.set_df_property(fieldname, "hidden", 0);
        }
    });
}

// Returns { field, message } for the first thing wrong with the typed expense, or null.
function getEntryProblem(frm) {
    const missing = ENTRY_FIELDS.find(f => !String(frm.doc[f] ?? "").trim() || frm.doc[f] === 0);
    if (missing) {
        const label = __(frm.fields_dict[missing]?.df.label || missing);
        return { field: missing, message: __("{0} is required to add an expense.", [label]) };
    }
    if (flt(frm.doc.expenditure) <= 0) {
        return { field: "expenditure", message: __("Amount must be more than zero.") };
    }
    return null;
}

// Moves the typed expense into the list as a "New" row, or back into the row it was taken
// from to be edited. Returns false if it is incomplete.
function addExpenseRow(frm) {
    const problem = getEntryProblem(frm);
    if (problem) {
        frappe.msgprint({ title: __("Expense Not Added"), message: problem.message, indicator: "red" });
        return false;
    }

    const period = getPeriodOfDate(frm.doc.expense_date);
    const values = {
        financial_year: period.financial_year,
        budget_plan: frm.doc.budget,
        quarters: period.quarter,
        donor: frm.doc.donor,
        expense_title: frm.doc.expense_title,
        expense_date: frm.doc.expense_date,
        grant_agreement: frm.doc.grant_agreement,
        grant_agreement_tranche: frm.doc.grant_tranche_name,
        category: frm.doc.budget_category,
        sub_category: frm.doc.budget_sub_category,
        utilised_amount: frm.doc.expenditure,
        receipt: frm.doc.receipt,
        notes: frm.doc.notes
    };
    const edited = getEditedRow(frm);
    if (edited) {
        Object.assign(edited, values);
        frm.dirty();
    } else {
        frm.add_child("utilisation_child_table", values);
    }
    frm.refresh_field("utilisation_child_table");

    clearTypedExpense(frm);
    return true;
}

function clearTypedExpense(frm) {
    frm.fms_editing = null;
    TYPED_FIELDS.forEach(f => frm.set_value(f, null));
    showEditing(frm);
    renderExpenseList(frm);
}

// The entry fields are only a scratch area for "Add expense"; they are not kept on the record.
function clearEntryFields(frm) {
    frm.fms_editing = null;
    frm.set_value('budget', null);
    frm.set_value('grant_agreement', null);
    frm.set_value('grant_tranche_name', null);
    frm.set_value("financial_year", null);
    frm.set_value("donor", null);
    frm.set_value("budget_category", null);
    frm.set_value("budget_sub_category", null);
    frm.set_value("expenditure", 0);
    frm.set_value("expense_title", null);
    frm.set_value("expense_date", null);
    frm.set_value("quarters", null);
    frm.set_value("receipt", null);
    frm.set_value("notes", null);
    showEditing(frm);
}

// Frappe saves the whole form as soon as a file is attached or cleared. Here the receipt is
// part of an expense that is still being typed, so that save would come too early: it asks
// about the unfinished expense, and on a new record it needs the record name first. The file
// is uploaded and set on the field as usual; only the save is left out.
function setUpReceipt(frm) {
    const control = frm.fields_dict.receipt;
    if (!control || control.fms_no_save) return;
    control.fms_no_save = true;

    control.$input?.html(`${frappe.utils.icon("attachment", "sm")}<span>${__("Attach a file")}</span>`);

    control.on_upload_complete = async function (attachment) {
        await this.parse_validate_and_set_in_model(attachment.file_url);
        this.frm.attachments.update_attachment(attachment);
        this.set_value(attachment.file_url);
    };

    control.clear_attachment = function () {
        frappe.confirm(__("Are you sure you want to delete the attachment?"), () => {
            this.frm.attachments.remove_attachment_by_filename(this.value, async () => {
                await this.parse_validate_and_set_in_model(null);
                this.refresh();
            });
        });
    };
}

// Frappe writes a Data value into a table cell as HTML. The table is not shown here, but it is
// still filled, so a title that holds markup would be run by the browser. These columns are
// written as plain text instead.
const asText = value => safe(value);
function escapeTableText(frm) {
    const grid = frm.fields_dict.utilisation_child_table.grid;
    ["expense_title", "grant_agreement_tranche"].forEach(fieldname => {
        const df = grid.docfields?.find(d => d.fieldname === fieldname);
        if (df && df.formatter !== asText) grid.update_docfield_property(fieldname, "formatter", asText);
    });
}

// Enter in the title or the amount adds the expense, and the quarter is shown with its months.
function setUpEntry(frm) {
    ["expense_title", "expenditure"].forEach(fieldname => {
        const control = frm.fields_dict[fieldname];
        control.$input?.off("keydown.fms_add").on("keydown.fms_add", e => {
            if (e.key !== "Enter" || e.shiftKey || e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return;
            e.preventDefault();

            // What was typed reaches the record only when the field is left: put it there first.
            Promise.resolve(control.parse_validate_and_set_in_model(control.get_input_value()))
                .then(() => frm.script_manager.trigger("create_expense_record"))
                .then(() => {
                    if (!frm.doc.expenditure) frm.fields_dict.budget_category.set_focus();
                })
                .catch(() => {});
        });
    });

    // Notes are one line until they are dragged taller: Frappe gives the box a fixed height.
    frm.fields_dict.notes.$input?.css("height", "");

    const quarter = frm.fields_dict.quarters;
    if (!quarter.df.formatter) quarter.df.formatter = value => safe(quarterLabel(value));

    // Frappe hides a read-only field that has no value. The year and the quarter keep their
    // place, so the fields beside them do not move when a date is chosen.
    ["financial_year", "quarters"].forEach(fieldname => {
        const df = frm.fields_dict[fieldname].df;
        if (df.get_status) return;
        df.get_status = control => frappe.perm.get_field_display_status(
            control.df, frappe.model.get_doc(control.doctype, control.docname), control.perm || control.frm?.perm
        );
        frm.refresh_field(fieldname);
    });
}

// Resolves to "add", "skip" (save without it) or "edit" (keep editing, also when closed).
function askAboutPendingExpense(frm) {
    return new Promise(resolve => {
        let choice = "edit";
        const edited = getEditedRow(frm);
        const title = frappe.utils.escape_html(frm.doc.expense_title || __("An expense"));
        const dialog = new frappe.ui.Dialog({
            title: edited ? __("Changes to an expense are not applied yet") : __("One expense is not added yet"),
            primary_action_label: edited ? __("Apply and save") : __("Add it and save"),
            primary_action() {
                choice = "add";
                dialog.hide();
            },
            secondary_action_label: edited ? __("Save without them") : __("Save without it"),
            secondary_action() {
                choice = "skip";
                dialog.hide();
            },
            on_hide() {
                resolve(choice);
            }
        });
        dialog.$body.append($("<p>").html(edited
            ? __("{0} for {1} is being edited. Saving now will keep it as it was.",
                [`<b>${title}</b>`, format_currency(frm.doc.expenditure)])
            : __("{0} for {1} is typed in but was not added to the list. Saving now will leave it out.",
                [`<b>${title}</b>`, format_currency(frm.doc.expenditure)])
        ));
        dialog.add_custom_action(__("Keep editing"), () => dialog.hide());
        dialog.show();
    });
}

// Financial years run from April to March, and Q1 is April to June: the same rule as
// get_financial_year_for_date and get_quarter_for_date on the server.
function getPeriodOfDate(value) {
    const match = /^(\d{4})-(\d{2})-\d{2}/.exec(value || "");
    if (!match) return { financial_year: null, quarter: null };

    const year = Number(match[1]);
    const month = Number(match[2]);
    const start_year = month >= 4 ? year : year - 1;
    return {
        financial_year: `${start_year}-${String(start_year + 1).slice(-2)}`,
        quarter: `Q${Math.floor(((month + 8) % 12) / 3) + 1}`
    };
}

function quarterMonths(quarter) {
    return {
        Q1: __("Apr \u2013 Jun"),
        Q2: __("Jul \u2013 Sep"),
        Q3: __("Oct \u2013 Dec"),
        Q4: __("Jan \u2013 Mar")
    }[quarter] || "";
}

// "Q3 · Oct – Dec"
function quarterLabel(quarter) {
    const months = quarterMonths(quarter);
    return months ? `${quarter} \u00b7 ${months}` : quarter || "";
}

// options: plain values, or { value, label } pairs whose label is already safe to show as HTML.
function setSelectOptions(frm, fieldname, options) {
    frm.set_df_property(fieldname, "options", options.length ? ["", ...options] : []);
}

// --------------------------
// What the entry fields offer
// --------------------------

// Each of these fills the choices of one field from what is chosen above it, and resolves once
// they are there. None of them changes what is chosen: the field handlers do that.

// No tranche is chosen for the user: the first one is often still pending, and an expense
// booked against the wrong tranche has to be cancelled and recorded again.
function loadTranches(frm) {
    frm.grant_doc = null;
    frm.set_value("grant_tranche_name", null);
    setSelectOptions(frm, "grant_tranche_name", []);
    renderBalances(frm);
    return fetchTranches(frm);
}

function fetchTranches(frm) {
    const name = frm.doc.grant_agreement;
    if (!name) return Promise.resolve();

    return frappe.db.get_doc("Grant Agreement", name).then(grant => {
        if (frm.doc.grant_agreement !== name) return;

        frm.grant_doc = grant;
        setSelectOptions(frm, "grant_tranche_name", (grant.tranche_table || []).map(tr => ({
            value: tr.tranche_name,
            label: frappe.utils.escape_html(`${tr.tranche_name} \u00b7 ${tr.tranche_status}`)
        })));
        renderBalances(frm);
    });
}

function fetchBudgetPlans(frm) {
    const financial_year = frm.doc.financial_year;
    if (!financial_year) {
        setSelectOptions(frm, "budget", []);
        frm.set_df_property("budget", "description", "");
        return Promise.resolve();
    }

    return frappe.db.get_list("Budget Plan", {
        fields: ["name"],
        filters: { financial_year, docstatus: 1 },
        order_by: "name",
        limit: 0
    }).then(response => {
        if (frm.doc.financial_year !== financial_year) return;

        const plans = response.map(doc => doc.name);
        setSelectOptions(frm, "budget", plans);
        frm.set_df_property("budget", "description", plans.length
            ? ""
            : __("No submitted Budget Plan for {0}.", [frappe.utils.escape_html(financial_year)]));
        // With one plan for the year there is nothing to choose between.
        if (plans.length === 1 && !frm.doc.budget && !frm.fms_filling) frm.set_value("budget", plans[0]);
    });
}

function fetchBudgetPlan(frm) {
    const name = frm.doc.budget;
    if (!name) return Promise.resolve();

    return frappe.db.get_doc("Budget Plan", name).then(budget => {
        if (frm.doc.budget !== name) return;

        if (budget.financial_year !== frm.doc.financial_year) {
            frappe.show_alert(__("Selected Budget does not match the selected Financial Year."), 5);
            frm.set_value("budget", null);
            return;
        }

        frm.budget_plan_doc = budget;
        setSelectOptions(frm, "budget_category", [...new Set(budget.budget_breakdown.map(i => i.budget_category))]);
        renderBalances(frm);
    });
}

// The names of budget sub-categories as they are shown, by document name.
const subCategoryLabels = {};
const subCategoryLabel = name => subCategoryLabels[name] || name || "";

function fetchSubCategories(frm) {
    const category = frm.doc.budget_category;
    const plan = frm.budget_plan_doc;
    const names = !category || !plan || plan.name !== frm.doc.budget ? [] : [...new Set(
        plan.budget_breakdown.filter(line => line.budget_category === category).map(line => line.budget_sub_category)
    )];
    if (!names.length) {
        setSelectOptions(frm, "budget_sub_category", []);
        return Promise.resolve();
    }

    return frappe.db.get_list("Budget Sub-Category", {
        fields: ["name", "budget_sub_category"],
        filters: { name: ["in", names] },
        order_by: "budget_sub_category",
        limit: 0
    }).then(response => {
        response.forEach(doc => (subCategoryLabels[doc.name] = doc.budget_sub_category));
        if (frm.doc.budget_category !== category || frm.doc.budget !== plan.name) return;

        setSelectOptions(frm, "budget_sub_category", names.map(name => ({
            value: name,
            label: frappe.utils.escape_html(subCategoryLabel(name))
        })));
    });
}

// --------------------------
// Editing a row
// --------------------------

// A row can be changed until the record is saved with it. From then on the server has checked
// it (UtilisationRecord.validate_added_expenses checks a row once, when it is added), so a
// saved row that is still "New" can be removed and added again, not changed.
const canBeEdited = row => row.utilisation_status === "New" && Boolean(row.__islocal);

// The row that is back in the entry fields, if it is still there and can still be changed.
function getEditedRow(frm) {
    if (!frm.fms_editing) return null;
    return (frm.doc.utilisation_child_table || [])
        .find(row => row.name === frm.fms_editing && canBeEdited(row)) || null;
}

// The entry card says whether "Add expense" adds a row or changes one.
function showEditing(frm) {
    const edited = getEditedRow(frm);
    if (!edited) frm.fms_editing = null;

    const button = frm.fields_dict.create_expense_record;
    button.df.icon = edited ? null : "add";
    button.set_label(edited ? __("Update expense") : __("Add expense"));
    frm.fields_dict.entry_hint.$wrapper.find(".fms-ur-enter-hint")
        .text(edited ? __("Press Enter to update") : __("Press Enter to add"));
}

// Puts a "New" row back into the entry fields. Each field is set after the choices it depends
// on are loaded: a select that is given a value it does not offer empties itself.
async function editExpenseRow(frm, row) {
    frm.fms_filling = true;
    frm.fms_editing = row.name;
    try {
        await frm.set_value("donor", row.donor);
        await frm.set_value("grant_agreement", row.grant_agreement);
        await fetchTranches(frm);
        await frm.set_value("grant_tranche_name", row.grant_agreement_tranche);

        const period = getPeriodOfDate(row.expense_date);
        await frm.set_value("expense_date", row.expense_date);
        setSelectOptions(frm, "financial_year", [period.financial_year].filter(Boolean));
        await frm.set_value({ financial_year: period.financial_year, quarters: period.quarter });
        await fetchBudgetPlans(frm);
        await frm.set_value("budget", row.budget_plan);
        frm.budget_plan_doc = null;
        await fetchBudgetPlan(frm);
        await frm.set_value("budget_category", row.category);
        await fetchSubCategories(frm);
        await frm.set_value({
            budget_sub_category: row.sub_category,
            expense_title: row.expense_title,
            expenditure: row.utilised_amount,
            receipt: row.receipt || null,
            notes: row.notes || null
        });
        // Lets the handlers of the fields above finish before they are listened to again.
        await new Promise(resolve => setTimeout(resolve, 50));
    } finally {
        frm.fms_filling = false;
    }

    showEditing(frm);
    renderExpenseList(frm);
    loadBalances(frm);
    frm.fields_dict.expense_title.set_focus();
}

// Takes a "New" row off the record, the way the table's own delete does: the check in
// before_utilisation_child_table_remove runs first and can refuse.
function removeExpenseRow(frm, row) {
    return frappe.run_serially([
        () => frm.script_manager.trigger("before_utilisation_child_table_remove", row.doctype, row.name),
        () => {
            frappe.model.clear_doc(row.doctype, row.name);
            frm.script_manager.trigger("utilisation_child_table_remove", row.doctype, row.name);
            frm.dirty();
            frm.refresh_field("utilisation_child_table");
        }
    ]).catch(() => {});
}

// --------------------------
// Balances
// --------------------------

// Fetches what submitted expenses have used of the chosen tranche and budget line. Expenses
// that are on this form but not submitted yet are added by renderBalances.
function loadBalances(frm) {
    const args = {
        grant_agreement: frm.doc.grant_agreement,
        tranche: frm.doc.grant_tranche_name,
        budget_plan: frm.doc.budget,
        category: frm.doc.budget_category,
        sub_category: frm.doc.budget_sub_category
    };
    const key = JSON.stringify(args);
    frm.balances_key = key;
    frm.balances = null;
    renderBalances(frm);

    const has_tranche = args.grant_agreement && args.tranche;
    const has_line = args.budget_plan && args.category && args.sub_category;
    if (!has_tranche && !has_line) return;

    frappe.call({
        method: "funder_management_system.utilisation_module.doctype.utilisation_record.utilisation_record.get_expense_balances",
        args
    }).then(({ message }) => {
        if (frm.balances_key !== key) return;
        frm.balances = message || {};
        renderBalances(frm);
    });
}

// Whole amounts are shown without ".00"; an amount with paise keeps them.
function money(amount) {
    amount = flt(amount);
    const currency = frappe.defaults.get_default("currency");
    return Number.isInteger(amount) ? format_currency(amount, currency, 0) : format_currency(amount, currency);
}
const safe = text => frappe.utils.escape_html(String(text ?? ""));

// The amount as it stands in the field, also while it is still being typed.
function getTypedAmount(frm) {
    const input = frm.fields_dict.expenditure?.$input;
    const typed = input?.is(":focus") ? flt(input.val()) : flt(frm.doc.expenditure);
    return typed > 0 ? typed : 0;
}

// The row that is being edited is left out: its amount is the one in the entry fields.
function sumNewRows(frm, matches) {
    return (frm.doc.utilisation_child_table || [])
        .filter(row => row.utilisation_status === "New" && row.name !== frm.fms_editing && matches(row))
        .reduce((total, row) => total + flt(row.utilised_amount), 0);
}

const pill = (label, color) => `<span class="indicator-pill no-indicator-dot whitespace-nowrap ${color}">${label}</span>`;

// One line of a balance card. dot: "used" or "pending", the colour it has in the bar above.
function figureLine(label, amount, options = {}) {
    return `
        <div class="fms-ur-figure ${options.total ? "is-total" : ""}">
            ${options.dot ? `<span class="fms-ur-dot is-${options.dot}"></span>` : ""}
            <span class="fms-ur-figure-label">${label}</span>
            <span class="fms-ur-figure-amount ${options.negative ? "text-danger" : ""}">${money(amount)}</span>
        </div>`;
}

// How much of a total is used: what is submitted, then what this page adds.
function usageBar(total, used, pending) {
    const share = amount => (total > 0 ? (Math.max(amount, 0) / total) * 100 : amount > 0 ? 100 : 0);
    const first = Math.min(share(used), 100);
    const second = Math.min(share(pending), 100 - first);
    const over = used + pending > total;
    const label = over ? __("More than all of it is used") : __("{0}% used", [Math.round(first + second)]);
    return `
        <div class="fms-ur-bar ${over ? "is-over" : ""}" role="img" aria-label="${label}">
            <span class="is-used" style="width: ${first.toFixed(2)}%"></span>
            <span class="is-pending" style="width: ${second.toFixed(2)}%"></span>
        </div>`;
}

function balanceCard(title, body, chip = "") {
    return `
        <div class="fms-ur-card">
            <div class="fms-ur-card-head">
                <div class="fms-ur-card-title">${title}</div>
                ${chip}
            </div>
            ${body}
        </div>`;
}

function trancheColor(status) {
    status = String(status || "");
    if (status.startsWith("Received")) return "green";
    if (status.startsWith("Pending")) return "yellow";
    return "gray";
}

function renderBalances(frm) {
    const typed = getTypedAmount(frm);
    const tranche = renderTrancheBalance(frm, typed);
    const line = renderBudgetLineBalance(frm, typed);

    // Under the amount: what this expense leaves, or by how much it goes over. It is a
    // warning only: recording an expense over the balance is still allowed.
    const notes = [];
    if (typed) {
        if (line) {
            notes.push(line.left < 0
                ? `<span class="text-danger">${__("{0} more than this budget line has left for {1}.", [money(-line.left), safe(line.quarter)])}</span>`
                : `<span class="text-success">${__("{0} will be left in this budget line.", [money(line.left)])}</span>`);
        }
        if (tranche && tranche.left < 0) {
            notes.push(`<span class="text-danger">${__("{0} more than {1} has left.", [money(-tranche.left), safe(tranche.name)])}</span>`);
        }
    }
    // Written straight into the field's help text: refreshing the field instead would put the
    // saved amount back into the box while a new one is being typed.
    frm.fields_dict.expenditure?.set_description(notes.join("<br>"));
}

// Returns { name, left } for the chosen tranche once its figures are loaded, else null.
function renderTrancheBalance(frm, typed) {
    const field = frm.fields_dict.tranche_balance;
    if (!field) return null;

    const grant = frm.grant_doc;
    if (!grant || grant.name !== frm.doc.grant_agreement) {
        field.$wrapper.html(balanceCard(__("Tranche"),
            `<p class="fms-ur-empty">${__("Choose a grant agreement and a tranche to see what is left.")}</p>`));
        return null;
    }

    const chosen = frm.doc.grant_tranche_name;
    const grant_line = `<div class="fms-ur-card-sub">${safe(grant.name)}</div>`;

    // Nothing chosen yet: every tranche of the grant, to choose from.
    if (!chosen) {
        const rows = (grant.tranche_table || []).map(tr => {
            const left = flt(tr.tranche_amount) - flt(tr.total_tranche_expenditure);
            return `
                <div class="fms-ur-option">
                    <span class="fms-ur-option-name">${safe(tr.tranche_name)}</span>
                    ${pill(safe(tr.tranche_status), trancheColor(tr.tranche_status))}
                    <span class="fms-ur-figure-amount ${left < 0 ? "text-danger" : ""}">${__("{0} left", [money(left)])}</span>
                </div>`;
        }).join("");
        field.$wrapper.html(balanceCard(__("Tranches"), `
            ${grant_line}
            ${rows || `<p class="fms-ur-empty">${__("This grant agreement has no tranches.")}</p>`}
            <p class="fms-ur-empty">${__("Choose a tranche to see what an expense leaves.")}</p>`));
        return null;
    }

    const figures = frm.balances?.tranche;
    if (!figures || figures.name !== chosen) {
        field.$wrapper.html(balanceCard(safe(chosen), grant_line));
        return null;
    }

    const pending = sumNewRows(frm, row =>
        row.grant_agreement === frm.doc.grant_agreement && row.grant_agreement_tranche === chosen);
    const left = figures.amount - figures.spent - pending - typed;
    const status = String(figures.status || "");
    field.$wrapper.html(balanceCard(safe(chosen), `
        ${grant_line}
        <div class="fms-ur-left">
            <div class="fms-ur-left-amount ${left < 0 ? "text-danger" : ""}">${money(left)}</div>
            <div class="fms-ur-card-sub">${__("left after the expenses on this page")}</div>
        </div>
        ${usageBar(figures.amount, figures.spent, pending + typed)}
        ${figureLine(status.startsWith("Received") ? __("Received") : __("Tranche amount"), figures.amount)}
        ${figureLine(__("Spent, submitted"), figures.spent, { dot: "used" })}
        ${figureLine(__("In this record, not submitted"), pending, { dot: "pending" })}
        ${figureLine(__("This expense"), typed, { dot: "pending" })}
        <hr>
        ${figureLine(__("Left"), left, { total: true, negative: left < 0 })}
        ${status.startsWith("Pending") ? `<p class="fms-ur-note text-warning">${__("This tranche has not been received yet.")}</p>` : ""}
        ${left < 0 ? `<p class="fms-ur-note text-danger">${__("{0} more than {1} has left. The expense can still be recorded.", [money(-left), safe(chosen)])}</p>` : ""}
    `, status ? pill(safe(status), trancheColor(status)) : ""));
    return { name: chosen, left };
}

// Returns { quarter, left } for the chosen budget line once its figures are loaded, else null.
function renderBudgetLineBalance(frm, typed) {
    const field = frm.fields_dict.budget_line_balance;
    if (!field) return null;

    const budget = frm.budget_plan_doc;
    if (!budget || budget.name !== frm.doc.budget) {
        field.$wrapper.html(balanceCard(__("Budget line"),
            `<p class="fms-ur-empty">${__("Choose an expense date, a category and a sub-category to see what is left.")}</p>`));
        return null;
    }

    const quarter = frm.doc.quarters;
    const sub_category = frm.doc.budget_sub_category;
    const figures = frm.balances?.budget_line;

    // No line chosen yet: what the plan holds for each quarter.
    if (!sub_category) {
        const quarters = ["Q1", "Q2", "Q3", "Q4"].map((q, i) => `
            <div class="fms-ur-option ${q === quarter ? "is-current" : ""}">
                <span class="fms-ur-option-name">${safe(quarterLabel(q))}</span>
                <span class="fms-ur-figure-amount">${money(budget[`total_quarter_${i + 1}_budget`])}</span>
            </div>`).join("");
        field.$wrapper.html(balanceCard(__("Budget line"), `
            <div class="fms-ur-card-sub">${safe(budget.name)}</div>
            ${quarters}
            ${figureLine(__("Planned for {0}", [safe(budget.financial_year)]), budget.yearly_budget, { total: true })}
            <p class="fms-ur-empty">${__("Choose a category and a sub-category to see what is left of the budget line.")}</p>`));
        return null;
    }

    const line_name = `${frm.doc.budget_category} \u203a ${subCategoryLabel(sub_category)}`;
    const line = `<div class="fms-ur-card-sub">${safe(line_name)}${quarter ? ` \u00b7 ${safe(quarter)} (${safe(quarterMonths(quarter))})` : ""}</div>`;
    if (!figures || !quarter) {
        field.$wrapper.html(balanceCard(__("Budget line"), line));
        return null;
    }

    const pending = sumNewRows(frm, row =>
        row.budget_plan === budget.name && row.category === frm.doc.budget_category
        && row.sub_category === sub_category && row.quarters === quarter);
    const planned = flt(figures.planned[quarter]);
    const spent = flt(figures.spent[quarter]);
    const left = planned - spent - pending - typed;
    field.$wrapper.html(balanceCard(__("Budget line"), `
        ${line}
        ${usageBar(planned, spent, pending + typed)}
        ${figureLine(__("Planned for {0}", [safe(quarter)]), planned)}
        ${figureLine(__("Used so far"), spent, { dot: "used" })}
        ${pending ? figureLine(__("In this record, not submitted"), pending, { dot: "pending" }) : ""}
        ${figureLine(__("This expense"), typed, { dot: "pending" })}
        <hr>
        ${figureLine(__("Left"), left, { total: true, negative: left < 0 })}
        ${left < 0 ? `<p class="fms-ur-note text-danger">${__("{0} more than this budget line has left for {1}. The expense can still be recorded.", [money(-left), safe(quarter)])}</p>` : ""}
    `));
    return { quarter, left };
}

// --------------------------
// Expenses in this record
// --------------------------

// How the status of a row is shown. "New" is a row with no Expense Item yet. "Amended" is a
// submitted Expense Item that replaced a cancelled one: it is counted like "Submitted".
const STATUSES = {
    New: { label: () => __("Not submitted"), color: "yellow" },
    Submitted: { label: () => __("Submitted"), color: "green" },
    Cancelled: { label: () => __("Cancelled"), color: "gray" },
    Amended: { label: () => __("Amended"), color: "blue" }
};
const statusOf = status => STATUSES[status] || { label: () => status || __("No status"), color: "blue" };
// Always offered as a filter. Any other status is offered when a row has it.
const USUAL_STATUSES = ["New", "Submitted", "Cancelled"];
// The statuses of rows whose Expense Item is submitted.
const COUNTED_STATUSES = ["Submitted", "Amended"];

const sumRows = (rows, statuses) => rows
    .filter(row => statuses.includes(row.utilisation_status))
    .reduce((total, row) => total + flt(row.utilised_amount), 0);

// The names of the sub-categories in the list are fetched once, and the list is drawn again.
function loadSubCategoryLabels(frm, rows) {
    const missing = [...new Set(rows.map(row => row.sub_category).filter(name => name && !(name in subCategoryLabels)))];
    if (!missing.length) return;

    missing.forEach(name => (subCategoryLabels[name] = null));
    frappe.db.get_list("Budget Sub-Category", {
        fields: ["name", "budget_sub_category"],
        filters: { name: ["in", missing] },
        limit: 0
    }).then(response => {
        response.forEach(doc => (subCategoryLabels[doc.name] = doc.budget_sub_category));
        renderExpenseList(frm);
    });
}

function expenseLine(frm, row, options) {
    const status = statusOf(row.utilisation_status);
    const is_new = row.utilisation_status === "New";
    const name = safe(row.expense_title) || __("No title");
    const title = row.expense_title ? name : `<span class="text-muted">${name}</span>`;
    const receipt = receiptUrl(row.receipt);
    const line = budgetLineOf(row);
    const classes = [
        "fms-ur-row",
        row.utilisation_status === "Cancelled" ? "is-cancelled" : "",
        row.name === frm.fms_editing ? "is-edited" : ""
    ].join(" ");

    return `
        <tr class="${classes}" data-name="${safe(row.name)}" title="${__("Row {0}", [cint(row.idx)])}">
            <td>${row.expense_date ? safe(frappe.datetime.str_to_user(row.expense_date)) : ""}</td>
            <td>
                <div class="fms-ur-title">
                    <button type="button" class="fms-ur-open" data-action="open" title="${__("See this expense")}">${title}</button>
                    ${receipt
                        ? `<a class="fms-ur-receipt" href="${safe(receipt)}" target="_blank" rel="noopener" title="${__("Receipt or bill")}" aria-label="${__("Receipt or bill")}">${frappe.utils.icon("attachment", "xs")}</a>`
                        : ""}
                </div>
                <div class="fms-ur-line-inline" title="${safe(line)}">${safe(line)}</div>
                ${row.notes ? `<div class="fms-ur-notes" title="${safe(row.notes)}">${safe(row.notes)}</div>` : ""}
                ${addedLine(row)}
            </td>
            <td class="fms-ur-line" title="${safe(line)}">${safe(line)}</td>
            <td title="${safe(row.grant_agreement)}">
                ${safe(row.grant_agreement_tranche)}
                ${options.many_grants ? `<div class="fms-ur-notes">${safe(row.donor)}</div>` : ""}
            </td>
            <td class="fms-ur-amount">${money(row.utilised_amount)}</td>
            <td>${pill(safe(status.label()), status.color)}</td>
            <td class="fms-ur-actions">
                ${options.editable && canBeEdited(row) ? `
                    <button type="button" class="btn btn-xs" data-action="edit" title="${__("Edit")}" aria-label="${__("Edit {0}", [name])}">${frappe.utils.icon("edit", "sm")}</button>` : ""}
                ${options.editable && is_new ? `
                    <button type="button" class="btn btn-xs" data-action="remove" title="${__("Remove")}" aria-label="${__("Remove {0}", [name])}">${frappe.utils.icon("delete", "sm")}</button>
                ` : ""}
            </td>
        </tr>`;
}

function renderExpenseList(frm) {
    const field = frm.fields_dict.expense_list;
    if (!field) return;

    const rows = frm.doc.utilisation_child_table || [];
    loadSubCategoryLabels(frm, rows);

    const counts = {};
    rows.forEach(row => (counts[row.utilisation_status || ""] = (counts[row.utilisation_status || ""] || 0) + 1));
    const filters = [
        { key: "all", label: __("All"), count: rows.length },
        ...[...new Set([...USUAL_STATUSES, ...Object.keys(counts)])].map(status => ({
            key: status, label: statusOf(status).label(), count: counts[status] || 0
        }))
    ];
    if (!filters.some(filter => filter.key === frm.fms_filter)) frm.fms_filter = "all";

    // What is still to be submitted comes first, the latest added on top. The rest by date.
    const shown = rows
        .filter(row => frm.fms_filter === "all" || (row.utilisation_status || "") === frm.fms_filter)
        .sort((a, b) => {
            const a_new = a.utilisation_status === "New", b_new = b.utilisation_status === "New";
            if (a_new !== b_new) return a_new ? -1 : 1;
            if (!a_new && a.expense_date !== b.expense_date) return a.expense_date < b.expense_date ? 1 : -1;
            return b.idx - a.idx;
        });
    const options = {
        editable: canEdit(frm),
        many_grants: new Set(rows.map(row => row.grant_agreement)).size > 1
    };
    const empty = rows.length
        ? __("No expenses with this status.")
        : options.editable
            ? __("No expenses yet. Fill in the expense above and choose Add expense.")
            : __("No expenses yet.");

    field.$wrapper.html(`
        <div class="fms-ur-list">
            <div class="fms-ur-list-head">
                <div class="fms-ur-card-title">${__("Expenses in this record")}</div>
                <div class="fms-ur-filters" role="group" aria-label="${__("Show expenses by status")}">
                    ${filters.map(filter => `
                        <button type="button" class="fms-ur-filter ${filter.key === frm.fms_filter ? "is-on" : ""}"
                            data-filter="${safe(filter.key)}" aria-pressed="${filter.key === frm.fms_filter}">
                            ${safe(filter.label)} ${filter.count}
                        </button>`).join("")}
                </div>
            </div>
            <div class="fms-ur-table-wrap">
                <table class="fms-ur-table">
                    <thead>
                        <tr>
                            <th class="fms-ur-col-date">${__("Date")}</th>
                            <th>${__("Title")}</th>
                            <th class="fms-ur-col-line">${__("Budget line")}</th>
                            <th class="fms-ur-col-tranche">${__("Tranche")}</th>
                            <th class="fms-ur-col-amount fms-ur-amount">${__("Amount")}</th>
                            <th class="fms-ur-col-status">${__("Status")}</th>
                            <th class="fms-ur-col-actions"><span class="sr-only">${__("Actions")}</span></th>
                        </tr>
                    </thead>
                    <tbody>
                        ${shown.map(row => expenseLine(frm, row, options)).join("")
                            || `<tr><td colspan="7" class="fms-ur-empty">${empty}</td></tr>`}
                    </tbody>
                </table>
            </div>
            <div class="fms-ur-list-foot">
                <span>${options.editable
                    ? __("Select an expense to see it in full, and to cancel or amend it.")
                    : __("Select an expense to see it in full.")}</span>
                <span class="fms-ur-totals">
                    <span>${__("Not submitted")} <b>${money(sumRows(rows, ["New"]))}</b></span>
                    <span>${__("Submitted")} <b>${money(sumRows(rows, COUNTED_STATUSES))}</b></span>
                </span>
            </div>
        </div>`);

    field.$wrapper.off("click.fms_ur").on("click.fms_ur", "[data-filter], [data-action], .fms-ur-row", function (event) {
        const filter = $(this).attr("data-filter");
        if (filter) {
            frm.fms_filter = filter;
            renderExpenseList(frm);
            return;
        }

        // A click on a button or a link inside a row is handled for that button or link only.
        const action = $(this).attr("data-action");
        if (action) event.stopPropagation();
        else if ($(event.target).closest("a, button").length) return;

        const name = $(this).closest("[data-name]").attr("data-name");
        const row = (frm.doc.utilisation_child_table || []).find(r => r.name === name);
        if (!row || frm.fms_filling) return;

        if (action === "remove") removeExpenseRow(frm, row);
        else if (action === "edit") startEditing(frm, row);
        else openExpense(frm, row);
    });

    updateHeader(frm);
}

// Puts a row that can still be changed back in the entry fields.
function startEditing(frm, row) {
    if (!canBeEdited(row)) return;

    // An expense that is typed but not added would be replaced by the row.
    const typed = !getEditedRow(frm) && (frm.doc.expenditure || frm.doc.expense_title);
    if (!typed) {
        editExpenseRow(frm, row);
    } else {
        frappe.confirm(
            __("The expense you are typing is not added yet. Editing another one will replace it."),
            () => editExpenseRow(frm, row)
        );
    }
}

// ---------------------------------------------------------------------------------------
// The preview of one expense. Selecting a row opens it. What it offers follows the status of
// the row and what the user may do with an Expense Item; the server checks each action again.

const EXPENSE_ITEM = "Expense Item";
const EXPENSE_ITEM_METHODS = "funder_management_system.utilisation_module.doctype.expense_item.expense_item";

// Only a file of this site or a web address is linked.
const receiptUrl = value => (/^(\/|https?:\/\/)/.test(value || "") ? value : null);
const budgetLineOf = row => `${row.category || ""} \u203a ${subCategoryLabel(row.sub_category)}`;

function fileNameOf(url) {
    const name = String(url).split("?")[0].split("/").pop();
    try {
        return decodeURIComponent(name) || url;
    } catch (e) {
        return name || url;
    }
}

function expenseRights() {
    const perm = frappe.perm.get_perm(EXPENSE_ITEM)[0] || {};
    // The corrected copy is a new Expense Item that is submitted at once.
    const copy = Boolean(perm.amend && perm.create && perm.submit);
    return {
        cancel: Boolean(perm.cancel),
        write: Boolean(perm.write),
        amend: copy,
        replace: copy && Boolean(perm.cancel)
    };
}

// ---------- Fields added through Customize Form ----------

// An expense is a row of this record and, once saved, an Expense Item. A site can add fields
// of its own to either. The list and the preview are drawn here and not by Frappe, so they
// show those fields from here: the ones marked "In List View" on the row under the title, and
// all of them in the preview. The server carries a field that both have under the same name
// from the row to the Expense Item, see get_carried_fields in expense_item.py.
const EXPENSE_ROW = "Expense Item Child Table";
const RECORD = "Utilisation Record";
const NEVER_SHOWN = ["Password", "Signature", "Geolocation", "Barcode"];
const FILE_FIELDS = ["Attach", "Attach Image"];
const LONG_FIELDS = ["Small Text", "Text", "Long Text", "Text Editor", "HTML Editor", "Markdown Editor", "Code", "JSON"];
const MARKUP_FIELDS = ["Text Editor", "HTML Editor"];

// The added fields of a doctype that hold a value, are not hidden and may be read by this
// user. A row has no rights of its own: it follows the record.
function addedFields(doctype, rights_of = doctype) {
    return (frappe.get_meta(doctype)?.fields || []).filter(df =>
        df.is_custom_field
        && !df.hidden
        && !frappe.model.no_value_type.includes(df.fieldtype)
        && !NEVER_SHOWN.includes(df.fieldtype)
        && frappe.perm.has_perm(rights_of, cint(df.permlevel), "read")
    );
}

// The value of an added field as plain text. Frappe's own formatters return HTML and leave
// what was typed as it is, so the value is put together here and escaped where it is shown.
function addedValue(df, value) {
    if (df.fieldtype === "Check") return cint(value) ? __("Yes") : __("No");
    if (value == null || value === "") return "";
    switch (df.fieldtype) {
        case "Date":
        case "Datetime":
            return frappe.datetime.str_to_user(value);
        case "Currency":
            return money(value);
        case "Float":
            return format_number(flt(value), null, cint(df.precision) || undefined);
        case "Percent":
            return `${format_number(flt(value), null, 2)}%`;
        case "Int":
            return String(cint(value));
        case "Duration":
            return frappe.utils.get_formatted_duration(value);
        case "Rating": {
            const out_of = cint(df.options) || 5;
            return __("{0} out of {1}", [Math.round(flt(value) * out_of), out_of]);
        }
        case "Link":
            return frappe.utils.get_link_title(df.options, value) || String(value);
        default:
            return MARKUP_FIELDS.includes(df.fieldtype)
                ? new DOMParser().parseFromString(String(value), "text/html").body.textContent.trim()
                : String(value);
    }
}

const addedLabel = df => safe(__(df.label || df.fieldname));

// The added fields of a row or an Expense Item as items of the preview.
function addedItems(fields, doc) {
    return fields.map(df => {
        const file = FILE_FIELDS.includes(df.fieldtype) && receiptUrl(doc[df.fieldname]);
        const value = file
            ? `<a href="${safe(file)}" target="_blank" rel="noopener">${frappe.utils.icon("attachment", "xs")} ${safe(fileNameOf(file))}</a>`
            : safe(addedValue(df, doc[df.fieldname]));
        const item = previewItem(addedLabel(df), value);
        return LONG_FIELDS.includes(df.fieldtype) ? `<div class="fms-ur-pv-wide">${item}</div>` : item;
    }).join("");
}

// One line for the list: the added fields of the row that are marked "In List View" and have
// something to show. A tick box is named only when it is ticked.
function addedLine(row) {
    const line = addedFields(EXPENSE_ROW, RECORD)
        .filter(df => df.in_list_view && !FILE_FIELDS.includes(df.fieldtype))
        .filter(df => (df.fieldtype === "Check" ? cint(row[df.fieldname]) : addedValue(df, row[df.fieldname])))
        .map(df => `${addedLabel(df)}: ${safe(addedValue(df, row[df.fieldname]))}`)
        .join(" \u00b7 ");
    return line ? `<div class="fms-ur-notes fms-ur-added" title="${line}">${line}</div>` : "";
}

// Fields that only the Expense Item has are read from it once the preview is open. They are
// read as a list: someone who may not see this Expense Item gets nothing back, not an error.
function showExpenseItemFields(dialog, row) {
    const item = row.utilisation_status !== "New" && row.expenditure_record_name;
    if (!item || !frappe.model.can_read(EXPENSE_ITEM)) return;

    const on_row = (frappe.get_meta(EXPENSE_ROW)?.fields || []).map(df => df.fieldname);
    const fields = addedFields(EXPENSE_ITEM).filter(df => !on_row.includes(df.fieldname));
    if (!fields.length) return;

    frappe.db.get_list(EXPENSE_ITEM, {
        filters: { name: item },
        fields: fields.map(df => df.fieldname),
        limit: 1
    }).then(found => {
        if (found?.length) dialog.$wrapper.find(".fms-ur-pv-grid").append(addedItems(fields, found[0]));
    });
}

const previewItem = (label, value) => `
    <div class="fms-ur-pv-item">
        <div class="fms-ur-pv-label">${label}</div>
        <div class="fms-ur-pv-value">${value || `<span class="text-muted">${__("None")}</span>`}</div>
    </div>`;

const previewNotice = (text, tone = "") => `
    <div class="fms-ur-pv-notice ${tone}">${frappe.utils.icon("solid-info", "sm")}<span>${text}</span></div>`;

function expenseDetails(row, notice) {
    const cancelled = row.utilisation_status === "Cancelled";
    const item = row.utilisation_status !== "New" && row.expenditure_record_name;
    const receipt = receiptUrl(row.receipt);
    const months = quarterMonths(row.quarters);
    const period = [row.financial_year, months ? `${row.quarters} (${months})` : row.quarters].filter(Boolean).join(" \u00b7 ");
    const grant = frappe.utils.get_link_title("Grant Agreement", row.grant_agreement) || row.grant_agreement;

    return `
        ${notice ? previewNotice(notice, "is-warning") : ""}
        <div class="fms-ur-pv-top">
            <div class="fms-ur-pv-amount ${cancelled ? "is-cancelled" : ""}">${money(row.utilised_amount)}</div>
            ${cancelled ? `<div class="fms-ur-pv-caption">${__("No longer counted against the tranche or the budget.")}</div>` : ""}
            ${item ? `
                <div class="fms-ur-pv-source">
                    <span>${safe(item)}</span>
                    <a href="${frappe.utils.get_form_link(EXPENSE_ITEM, item)}">${__("Open full form")} ${frappe.utils.icon("external-link", "xs")}</a>
                </div>` : ""}
        </div>
        <div class="fms-ur-pv-grid">
            ${previewItem(__("Expense date"), row.expense_date ? safe(frappe.datetime.str_to_user(row.expense_date)) : "")}
            ${previewItem(__("Financial year and quarter"), safe(period))}
            ${previewItem(__("Budget line"), safe(budgetLineOf(row)))}
            ${previewItem(__("Budget plan"), safe(row.budget_plan))}
            ${previewItem(__("Donor"), safe(row.donor))}
            ${previewItem(__("Grant agreement"), safe(grant))}
            ${previewItem(__("Tranche"), safe(row.grant_agreement_tranche))}
            ${previewItem(__("Receipt or bill"), receipt
                ? `<a href="${safe(receipt)}" target="_blank" rel="noopener">${frappe.utils.icon("attachment", "xs")} ${safe(fileNameOf(receipt))}</a>`
                : safe(row.receipt))}
            <div class="fms-ur-pv-wide">${previewItem(__("Notes"), safe(row.notes))}</div>
            ${addedItems(addedFields(EXPENSE_ROW, RECORD), row)}
        </div>`;
}

function openExpense(frm, row) {
    frappe.model.with_doctype(EXPENSE_ITEM, () => showExpense(frm, row));
}

function showExpense(frm, row) {
    const status = statusOf(row.utilisation_status);
    const is_new = row.utilisation_status === "New";
    const cancelled = row.utilisation_status === "Cancelled";
    const live = COUNTED_STATUSES.includes(row.utilisation_status);
    const item = !is_new && row.expenditure_record_name;
    const rights = item ? expenseRights() : {};
    const editable = canEdit(frm);
    const can = {
        cancel: live && rights.cancel,
        details: live && rights.write,
        replace: live && rights.replace,
        amend: cancelled && rights.amend,
        edit: is_new && editable && canBeEdited(row),
        remove: is_new && editable
    };

    // Cancelling or amending saves the record on the server, and the form is then read
    // again. Expenses on the form that are not saved yet would be lost, so they come first.
    const on_server = can.cancel || can.details || can.replace || can.amend;
    const waiting = (frm.doc.utilisation_child_table || []).filter(r => r.__islocal).length;
    const blocked = on_server && (frm.is_new() || frm.is_dirty());
    let notice = "";
    if (blocked) {
        notice = waiting
            ? (waiting === 1
                ? __("This record has 1 expense that is not saved yet. Save the record, then cancel or amend this one.")
                : __("This record has {0} expenses that are not saved yet. Save the record, then cancel or amend this one.", [waiting]))
            : __("This record has changes that are not saved yet. Save the record, then cancel or amend this expense.");
    } else if (is_new) {
        notice = __("Not submitted yet. It is submitted when you save the record.");
    }

    const dialog = new frappe.ui.Dialog({
        title: safe(row.expense_title) || __("No title"),
        fields: [{ fieldtype: "HTML", fieldname: "preview" }]
    });
    dialog.$wrapper.addClass("fms-ur-preview");
    dialog.$wrapper.find(".modal-title").after(pill(safe(status.label()), status.color));
    dialog.fields_dict.preview.$wrapper.html(expenseDetails(row, notice));
    showExpenseItemFields(dialog, row);
    // The link to the full form leaves this page.
    dialog.$wrapper.on("click", ".fms-ur-pv-source a", () => dialog.hide());

    const form = mode => {
        dialog.hide();
        openExpenseForm(frm, row, mode);
    };
    if (can.cancel) dialog.add_custom_action(__("Cancel expense"), () => confirmCancel(frm, row, dialog, rights), "fms-ur-danger");
    if (can.remove) {
        dialog.add_custom_action(__("Remove"), () => {
            dialog.hide();
            removeExpenseRow(frm, row);
        }, "fms-ur-danger");
    }
    if (can.details) {
        dialog.set_secondary_action(() => form("details"));
        dialog.set_secondary_action_label(__("Edit receipt and notes"));
    }
    if (can.replace) dialog.set_primary_action(__("Cancel and amend"), () => form("amend"));
    if (can.amend) dialog.set_primary_action(__("Amend"), () => form("amend"));
    if (can.edit) {
        dialog.set_primary_action(__("Edit"), () => {
            dialog.hide();
            startEditing(frm, row);
        });
    }
    if (blocked) dialog.footer.find("button").prop("disabled", true);

    dialog.show();

    if (cancelled && item) {
        frappe.db.get_value(EXPENSE_ITEM, item, ["modified", "modified_by"]).then(({ message }) => {
            if (!message?.modified_by) return;
            dialog.$wrapper.find(".fms-ur-pv-caption").text(
                __("Cancelled by {0} on {1}. No longer counted against the tranche or the budget.", [
                    frappe.user.full_name(message.modified_by),
                    frappe.datetime.str_to_user(String(message.modified).split(" ")[0])
                ])
            );
        });
    }
}

// Runs one action on the server, then shows the record as the server now has it.
function runExpenseAction(frm, call, done, dialogs) {
    return frappe.call({ ...call, freeze: true }).then(() => {
        dialogs.forEach(dialog => dialog.hide());
        frappe.show_alert({ message: done, indicator: "green" });
        return frm.reload_doc();
    });
}

function confirmCancel(frm, row, preview, rights) {
    const confirm = new frappe.ui.Dialog({
        title: __("Cancel this expense?"),
        fields: [{ fieldtype: "HTML", fieldname: "message" }],
        primary_action_label: __("Cancel expense"),
        primary_action: () => runExpenseAction(frm, {
            method: "frappe.client.cancel",
            args: { doctype: EXPENSE_ITEM, name: row.expenditure_record_name }
        }, __("Expense cancelled"), [confirm, preview]),
        secondary_action_label: __("Keep it"),
        secondary_action: () => confirm.hide()
    });
    confirm.$wrapper.addClass("fms-ur-preview");
    const effect = __("It will no longer count against {0} or the {1} budget line.", [
        safe(row.grant_agreement_tranche), safe(budgetLineOf(row))
    ]);
    const after = rights.amend
        ? __("It stays in the list as Cancelled, and can be amended later.")
        : __("It stays in the list as Cancelled.");
    confirm.fields_dict.message.$wrapper.html(`
        <p class="fms-ur-pv-subject"><b>${safe(row.expense_title) || __("No title")}</b> \u00b7 <b>${money(row.utilised_amount)}</b></p>
        <p class="text-muted">${effect} ${after}</p>`);
    confirm.show();
}

// "amend": a corrected copy takes the place of the expense. "details": the receipt and the
// notes of a submitted expense, the two things that can change while it stays submitted.
function openExpenseForm(frm, row, mode) {
    const amend = mode === "amend";
    const live = COUNTED_STATUSES.includes(row.utilisation_status);
    const item = row.expenditure_record_name;
    const fields = [];
    if (amend) {
        fields.push(
            { fieldtype: "HTML", fieldname: "about" },
            { fieldtype: "Data", fieldname: "expense_title", label: __("Expense title"), reqd: 1 },
            { fieldtype: "Section Break", hide_border: 1 },
            {
                fieldtype: "Date", fieldname: "expense_date", label: __("Expense date"), reqd: 1,
                description: row.financial_year
                    ? __("Must stay in {0}, the year of the budget plan.", [safe(row.financial_year)])
                    : ""
            },
            { fieldtype: "Column Break" },
            { fieldtype: "Currency", fieldname: "utilised_amount", label: __("Amount"), reqd: 1 },
            { fieldtype: "Section Break", hide_border: 1 }
        );
    }
    fields.push(
        {
            // Kept with the record, like the receipts attached while an expense is typed.
            fieldtype: "Attach", fieldname: "receipt", label: __("Receipt or bill"),
            options: { doctype: frm.doctype, docname: frm.docname }
        },
        { fieldtype: "Small Text", fieldname: "notes", label: __("Notes") }
    );

    const dialog = new frappe.ui.Dialog({
        title: amend ? __("Amend expense") : __("Receipt and notes"),
        fields,
        primary_action_label: amend ? __("Submit amended expense") : __("Save"),
        primary_action: () => {
            const values = dialog.get_values(true) || {};
            const details = { receipt: values.receipt || "", notes: values.notes || "" };
            if (!amend) {
                runExpenseAction(frm, {
                    method: "frappe.client.set_value",
                    args: { doctype: EXPENSE_ITEM, name: item, fieldname: details }
                }, __("Expense updated"), [dialog]);
                return;
            }
            runExpenseAction(frm, {
                method: `${EXPENSE_ITEM_METHODS}.amend_expense_item`,
                args: {
                    expense_item: item,
                    changes: {
                        expense_title: values.expense_title,
                        expense_date: values.expense_date,
                        utilised_amount: values.utilised_amount,
                        ...details
                    }
                }
            }, __("Amended expense submitted"), [dialog]);
        },
        secondary_action_label: __("Back"),
        secondary_action: () => {
            dialog.hide();
            showExpense(frm, row);
        }
    });
    dialog.$wrapper.addClass("fms-ur-preview");
    // Frappe gives the box a fixed height in its style attribute; the stylesheet sets it.
    dialog.fields_dict.notes.$input?.css("height", "");
    dialog.set_values({
        expense_title: row.expense_title,
        expense_date: row.expense_date,
        utilised_amount: row.utilised_amount,
        receipt: row.receipt,
        notes: row.notes
    });

    if (amend) {
        const subject = `${safe(row.expense_title) || __("No title")} (${money(row.utilised_amount)})`;
        const place = [safe(budgetLineOf(row)), safe(row.grant_agreement_tranche)];
        dialog.fields_dict.about.$wrapper.html(previewNotice(live
            ? __("{0} is cancelled and this corrected copy takes its place. It stays on {1} and {2}. To move it, cancel it and add a new expense.", [subject, ...place])
            : __("This corrected copy is submitted in place of the cancelled {0}. It stays on {1} and {2}.", [subject, ...place])));
        showAmendedBalance(dialog, row, live);
    }
    dialog.show();
}

// Under the amount of a corrected copy: what it leaves in its budget line, as the entry
// fields show for a new expense. The submitted expense it replaces is given back first.
function showAmendedBalance(dialog, row, live) {
    const amount = dialog.fields_dict.utilised_amount;
    const given_back = live ? flt(row.utilised_amount) : 0;
    let balances = null;

    const show = () => {
        const typed = amount.$input.is(":focus") ? flt(amount.$input.val()) : flt(amount.get_value());
        const notes = [];
        const line = balances?.budget_line;
        if (line && typed > 0) {
            const quarter = getPeriodOfDate(dialog.get_value("expense_date")).quarter || row.quarters;
            const left = flt(line.planned[quarter]) - flt(line.spent[quarter])
                + (quarter === row.quarters ? given_back : 0) - typed;
            notes.push(left < 0
                ? `<span class="text-danger">${__("{0} more than this budget line has left for {1}.", [money(-left), safe(quarter)])}</span>`
                : `<span class="text-success">${__("{0} will be left in this budget line.", [money(left)])}</span>`);
        }
        const tranche = balances?.tranche;
        if (tranche && typed > 0) {
            const left = flt(tranche.amount) - flt(tranche.spent) + given_back - typed;
            if (left < 0) {
                notes.push(`<span class="text-danger">${__("{0} more than {1} has left.", [money(-left), safe(tranche.name)])}</span>`);
            }
        }
        amount.set_description(notes.join("<br>"));
    };

    amount.$input.on("input", frappe.utils.debounce(show, 200)).on("blur", () => setTimeout(show, 100));
    dialog.fields_dict.expense_date.df.onchange = show;
    frappe.call({
        method: "funder_management_system.utilisation_module.doctype.utilisation_record.utilisation_record.get_expense_balances",
        args: {
            grant_agreement: row.grant_agreement,
            tranche: row.grant_agreement_tranche,
            budget_plan: row.budget_plan,
            category: row.category,
            sub_category: row.sub_category
        }
    }).then(({ message }) => {
        balances = message || {};
        show();
    });
}

// Beside the title: how many expenses wait to be submitted. On the button: what saving does.
function updateHeader(frm) {
    const count = (frm.doc.utilisation_child_table || []).filter(row => row.utilisation_status === "New").length;

    const $title = frm.page.$title_area.find(".title-text").parent();
    let $chip = $title.find(".fms-ur-chip");
    if (!count) {
        $chip.remove();
    } else {
        if (!$chip.length) {
            $chip = $('<span class="indicator-pill no-indicator-dot whitespace-nowrap yellow fms-ur-chip"></span>').appendTo($title);
        }
        $chip.text(count === 1 ? __("1 not submitted") : __("{0} not submitted", [count]));
    }

    const $save = frm.page.btn_primary;
    if (frm.toolbar?.current_status !== "Save" || $save.hasClass("hide")) return;
    const label = !count
        ? __("Save")
        : count === 1 ? __("Save and submit 1 expense") : __("Save and submit {0} expenses", [count]);
    if ($save.text().trim() !== label) $save.text(label);
}

// Real-time reload handler
frappe.realtime.on("reload_utilisation", data => {
    if (cur_frm && cur_frm.doc.name === data.utilisation) cur_frm.reload_doc();
});
