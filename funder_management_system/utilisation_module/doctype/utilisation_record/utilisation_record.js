// Copyright (c) 2025, Tech4Good Community
// For license information, please see license.txt

frappe.ui.form.on("Utilisation Record", {
    onload(frm) {
        frm.trigger("set_donor_list");
    },
    refresh: function (frm) {
        if (!frm.doc.__islocal) {
            renderExpenseButtons(frm)
            frm.trigger("check_if_child_table_is_updated");
        }

        // Rows are added with the "Add Expense" button only. A row can be removed while it is
        // still "New": see before_utilisation_child_table_remove at the end of this file.
        frm.set_df_property("utilisation_child_table", "cannot_add_rows", true);
        // "Delete All" empties the table without running that check, so it is not offered.
        // "Delete" stays: it checks each selected row.
        frm.fields_dict.utilisation_child_table.grid.remove_all_rows_button?.addClass("d-none");

        frm.set_df_property("grant_agreement", "only_select", 1);

        keepReceiptOffTheSave(frm);

        // The balances follow the amount while it is typed, not only once the field is left.
        frm.fields_dict.expenditure.$input
            ?.off("input.fms_balances")
            .on("input.fms_balances", frappe.utils.debounce(() => renderBalances(frm), 200))
            .off("blur.fms_balances")
            .on("blur.fms_balances", () => setTimeout(() => renderBalances(frm), 100));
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

    donor(frm) {
        frm.set_query("grant_agreement", () =>
            frm.doc.donor ? { filters: { donor: frm.doc.donor } } : {}
        );
        frm.set_value("grant_agreement", null);
        frm.set_value("grant_tranche_name", null);
    },

    grant_agreement(frm) {
        const { grant_agreement, donor } = frm.doc;

        if (grant_agreement && !donor) {
            frm.set_value("grant_agreement", null);
            frm.fields_dict.donor.set_focus();
            return;
        }

        loadTranches(frm);
    },

    grant_tranche_name(frm) {
        loadBalances(frm);
    },

    // The financial year and the quarter of an expense are those of its date. The server works
    // them out the same way (UtilisationRecord.set_period_from_date) and refuses a date outside
    // the year of the budget plan.
    expense_date(frm) {
        const period = getPeriodOfDate(frm.doc.expense_date);
        frm.set_value("quarters", period.quarter);
        if (period.financial_year !== (frm.doc.financial_year || null)) {
            setSelectOptions(frm, "financial_year", [period.financial_year].filter(Boolean));
            frm.set_value("financial_year", period.financial_year);
        }
        renderBalances(frm);
    },

    budget_category(frm) {
        frm.set_value("budget_sub_category", null);
        frm.trigger("set_budget_sub_category");
    },

    budget_sub_category(frm) {
        loadBalances(frm);
    },

    expenditure(frm) {
        renderBalances(frm);
    },

    // A budget plan belongs to one financial year, so a new year means another plan.
    financial_year(frm) {
        frm.set_value("budget", null);
        frm.trigger("set_budget_plan");
    },

    set_budget_plan(frm) {
        const financial_year = frm.doc.financial_year;
        if (!financial_year) {
            setSelectOptions(frm, "budget", []);
            frm.set_df_property("budget", "description", "");
            return;
        }

        frappe.db.get_list("Budget Plan", {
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
            if (plans.length === 1 && !frm.doc.budget) frm.set_value("budget", plans[0]);
        });
    },

    // Only the lines of the chosen budget plan can be booked against: the server refuses a
    // sub-category the plan has no line for (UtilisationRecord.validate_budget_line).
    set_budget_sub_category(frm) {
        const category = frm.doc.budget_category;
        const plan = frm.budget_plan_doc;
        const names = !category || !plan || plan.name !== frm.doc.budget ? [] : [...new Set(
            plan.budget_breakdown.filter(line => line.budget_category === category).map(line => line.budget_sub_category)
        )];
        if (!names.length) {
            setSelectOptions(frm, "budget_sub_category", []);
            return;
        }

        frappe.db.get_list("Budget Sub-Category", {
            fields: ["name", "budget_sub_category"],
            filters: { name: ["in", names] },
            order_by: "budget_sub_category",
            limit: 0
        }).then(response => {
            if (frm.doc.budget_category !== category || frm.doc.budget !== plan.name) return;

            frm.budget_sub_category_labels = {};
            response.forEach(doc => (frm.budget_sub_category_labels[doc.name] = doc.budget_sub_category));
            setSelectOptions(frm, "budget_sub_category", names.map(name => ({
                value: name,
                label: frappe.utils.escape_html(frm.budget_sub_category_labels[name] || name)
            })));
        });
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
        const name = frm.doc.budget;
        frm.budget_plan_doc = null;
        frm.set_value("budget_category", null);
        setSelectOptions(frm, "budget_category", []);
        renderBalances(frm);
        if (!name) return;

        frappe.db.get_doc("Budget Plan", name).then(budget => {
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
    }
});

// --------------------------
// Helper Functions
// --------------------------

// Everything "Add Expense" needs, in the order the fields appear on the form. The financial
// year and the quarter are not here: they come from the expense date.
const ENTRY_FIELDS = [
    "donor", "grant_agreement", "grant_tranche_name",
    "expense_date", "budget", "budget_category", "budget_sub_category",
    "expense_title", "expenditure"
];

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

// Moves the typed expense into the table as a "New" row. Returns false if it is incomplete.
function addExpenseRow(frm) {
    const problem = getEntryProblem(frm);
    if (problem) {
        frappe.msgprint({ title: __("Expense Not Added"), message: problem.message, indicator: "red" });
        return false;
    }

    const period = getPeriodOfDate(frm.doc.expense_date);
    frm.add_child("utilisation_child_table", {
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
    });
    frm.refresh_field("utilisation_child_table");

    // The funding source, the date and the budget plan stay for the next expense.
    ["budget_category", "budget_sub_category", "expense_title", "expenditure", "receipt", "notes"]
        .forEach(f => frm.set_value(f, null));
    return true;
}

// The entry fields are only a scratch area for "Add Expense"; they are not kept on the record.
function clearEntryFields(frm) {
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
}

// Frappe saves the whole form as soon as a file is attached or cleared. Here the receipt is
// part of an expense that is still being typed, so that save would come too early: it asks
// about the unfinished expense, and on a new record it needs the record name first. The file
// is uploaded and set on the field as usual; only the save is left out.
function keepReceiptOffTheSave(frm) {
    const control = frm.fields_dict.receipt;
    if (!control || control.fms_no_save) return;
    control.fms_no_save = true;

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

// Resolves to "add", "skip" (save without it) or "edit" (keep editing, also when closed).
function askAboutPendingExpense(frm) {
    return new Promise(resolve => {
        let choice = "edit";
        const title = frappe.utils.escape_html(frm.doc.expense_title || __("An expense"));
        const dialog = new frappe.ui.Dialog({
            title: __("One expense is not added yet"),
            primary_action_label: __("Add it and save"),
            primary_action() {
                choice = "add";
                dialog.hide();
            },
            secondary_action_label: __("Save without it"),
            secondary_action() {
                choice = "skip";
                dialog.hide();
            },
            on_hide() {
                resolve(choice);
            }
        });
        dialog.$body.append($("<p>").html(__(
            "{0} for {1} is typed in but was not added to the list. Saving now will leave it out.",
            [`<b>${title}</b>`, format_currency(frm.doc.expenditure)]
        )));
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

// options: plain values, or { value, label } pairs whose label is already safe to show as HTML.
function setSelectOptions(frm, fieldname, options) {
    frm.set_df_property(fieldname, "options", options.length ? ["", ...options] : []);
}

// No tranche is chosen for the user: the first one is often still pending, and an expense
// booked against the wrong tranche has to be cancelled and recorded again.
function loadTranches(frm) {
    const name = frm.doc.grant_agreement;
    frm.grant_doc = null;
    frm.set_value("grant_tranche_name", null);
    setSelectOptions(frm, "grant_tranche_name", []);
    renderBalances(frm);
    if (!name) return;

    frappe.db.get_doc("Grant Agreement", name).then(grant => {
        if (frm.doc.grant_agreement !== name) return;

        frm.grant_doc = grant;
        setSelectOptions(frm, "grant_tranche_name", (grant.tranche_table || []).map(tr => ({
            value: tr.tranche_name,
            label: frappe.utils.escape_html(`${tr.tranche_name} \u00b7 ${tr.tranche_status}`)
        })));
        renderBalances(frm);
    });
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

const money = amount => format_currency(flt(amount), frappe.defaults.get_default("currency"));
const safe = text => frappe.utils.escape_html(String(text ?? ""));

// The amount as it stands in the field, also while it is still being typed.
function getTypedAmount(frm) {
    const input = frm.fields_dict.expenditure?.$input;
    const typed = input?.is(":focus") ? flt(input.val()) : flt(frm.doc.expenditure);
    return typed > 0 ? typed : 0;
}

function sumNewRows(frm, matches) {
    return (frm.doc.utilisation_child_table || [])
        .filter(row => row.utilisation_status === "New" && matches(row))
        .reduce((total, row) => total + flt(row.utilised_amount), 0);
}

function balanceLine(label, amount, options = {}) {
    const cls = options.strong ? "font-weight-bold" : "";
    const color = options.negative ? "text-danger" : "";
    return `<tr class="${cls}"><td>${label}</td><td class="text-right ${color}">${money(amount)}</td></tr>`;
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
    const field = frm.fields_dict.grant_table_view_section;
    const grant = frm.grant_doc;
    if (!field || !grant || grant.name !== frm.doc.grant_agreement) {
        field?.$wrapper.empty();
        return null;
    }

    const chosen = frm.doc.grant_tranche_name;
    const rows = (grant.tranche_table || []).map(tr => {
        const left = flt(tr.tranche_amount) - flt(tr.total_tranche_expenditure);
        return `
            <tr class="${tr.tranche_name === chosen ? "font-weight-bold" : ""}">
                <td>${safe(tr.tranche_name)}</td>
                <td>${safe(tr.tranche_status)}</td>
                <td class="text-right">${money(tr.tranche_amount)}</td>
                <td class="text-right">${money(tr.total_tranche_expenditure)}</td>
                <td class="text-right ${left < 0 ? "text-danger" : ""}">${money(left)}</td>
            </tr>`;
    }).join("");

    let detail = `<p class="text-muted small">${__("Choose a tranche to see what is left of it.")}</p>`;
    let result = null;
    const figures = frm.balances?.tranche;
    if (chosen && figures && figures.name === chosen) {
        const pending = sumNewRows(frm, row =>
            row.grant_agreement === frm.doc.grant_agreement && row.grant_agreement_tranche === chosen);
        const left = figures.amount - figures.spent - pending - typed;
        result = { name: chosen, left };
        detail = `
            <table class="table table-sm mb-0">
                <tbody>
                    ${balanceLine(__("{0}, tranche amount", [safe(chosen)]), figures.amount)}
                    ${balanceLine(__("Spent, submitted"), figures.spent)}
                    ${balanceLine(__("In this record, not submitted"), pending)}
                    ${balanceLine(__("This expense"), typed)}
                    ${balanceLine(__("Left"), left, { strong: true, negative: left < 0 })}
                </tbody>
            </table>
            ${String(figures.status || "").startsWith("Pending") ? `<p class="text-warning small mt-2 mb-0">${__("This tranche has not been received yet.")}</p>` : ""}
            ${left < 0 ? `<p class="text-danger small mt-2 mb-0">${__("{0} more than {1} has left. The expense can still be recorded.", [money(-left), safe(chosen)])}</p>` : ""}`;
    } else if (chosen) {
        detail = "";
    }

    field.$wrapper.html(`
        <div class="frappe-control mt-2 w-100">
            <label class="control-label fw-bold">${__("Tranches of {0}", [safe(grant.name)])}</label>
            <div class="control-value">
                <table class="table table-bordered table-sm w-100">
                    <thead class="table-light">
                        <tr>
                            <th>${__("Tranche")}</th><th>${__("Status")}</th>
                            <th class="text-right">${__("Amount")}</th>
                            <th class="text-right">${__("Spent")}</th>
                            <th class="text-right">${__("Left")}</th>
                        </tr>
                    </thead>
                    <tbody>${rows}</tbody>
                </table>
                ${detail}
            </div>
        </div>
    `);
    return result;
}

// Returns { quarter, left } for the chosen budget line once its figures are loaded, else null.
function renderBudgetLineBalance(frm, typed) {
    const field = frm.fields_dict.budget_table_view_section;
    const budget = frm.budget_plan_doc;
    if (!field || !budget || budget.name !== frm.doc.budget) {
        field?.$wrapper.empty();
        return null;
    }

    const quarter = frm.doc.quarters;
    const quarters = ["Q1", "Q2", "Q3", "Q4"];
    const plan_cells = quarters.map((q, i) =>
        `<td class="text-right ${q === quarter ? "font-weight-bold" : ""}">${money(budget[`total_quarter_${i + 1}_budget`])}</td>`).join("");

    let detail = `<p class="text-muted small">${__("Choose a category and a sub-category to see what is left of the budget line.")}</p>`;
    let result = null;
    const figures = frm.balances?.budget_line;
    const sub_category = frm.doc.budget_sub_category;
    if (sub_category && figures && quarter) {
        const pending = sumNewRows(frm, row =>
            row.budget_plan === budget.name && row.category === frm.doc.budget_category
            && row.sub_category === sub_category && row.quarters === quarter);
        const planned = flt(figures.planned[quarter]);
        const spent = flt(figures.spent[quarter]);
        const left = planned - spent - pending - typed;
        const line_name = `${frm.doc.budget_category} \u203a ${frm.budget_sub_category_labels?.[sub_category] || sub_category}`;
        result = { quarter, left };
        detail = `
            <table class="table table-sm mb-0">
                <tbody>
                    ${balanceLine(__("{0}, planned for {1}", [safe(line_name), safe(quarter)]), planned)}
                    ${balanceLine(__("Used so far, submitted"), spent)}
                    ${balanceLine(__("In this record, not submitted"), pending)}
                    ${balanceLine(__("This expense"), typed)}
                    ${balanceLine(__("Left"), left, { strong: true, negative: left < 0 })}
                </tbody>
            </table>
            ${left < 0 ? `<p class="text-danger small mt-2 mb-0">${__("{0} more than this budget line has left for {1}. The expense can still be recorded.", [money(-left), safe(quarter)])}</p>` : ""}`;
    } else if (sub_category) {
        detail = "";
    }

    field.$wrapper.html(`
        <div class="frappe-control mt-2 w-100">
            <label class="control-label fw-bold">${__("Budget Plan {0}, {1}", [safe(budget.name), safe(budget.financial_year)])}</label>
            <div class="control-value">
                <table class="table table-bordered table-sm w-100">
                    <thead class="table-light">
                        <tr>${quarters.map(q => `<th class="text-right">${q}</th>`).join("")}<th class="text-right">${__("Total")}</th></tr>
                    </thead>
                    <tbody>
                        <tr>${plan_cells}<td class="text-right">${money(budget.yearly_budget)}</td></tr>
                    </tbody>
                </table>
                ${detail}
            </div>
        </div>
    `);
    return result;
}

function renderExpenseButtons(frm) {
    frappe.call({
        method: "funder_management_system.utilisation_module.doctype.utilisation_record.utilisation_record.count_expense_items",
        args: { urn: frm.doc.name },
        callback({ message }) {
            const counts = message || {};
            const buttons = [
                { label: "Submitted Expense Items", status: 1, color: "btn-primary", count: counts[1] },
                { label: "Cancelled Expense Items", status: 2, color: "btn-danger", count: counts[2] }
            ];

            buttons.forEach(cfg => {
                const btn = frm.add_custom_button(`${__(cfg.label)} (${cfg.count})`, () =>
                    frappe.set_route("List", "Expense Item", { urn: frm.doc.name, docstatus: cfg.status })
                );
                $(btn).removeClass("btn-default").addClass(cfg.color);
            });
        }
    });
}

// Real-time reload handler
frappe.realtime.on("reload_utilisation", data => {
    if (cur_frm && cur_frm.doc.name === data.utilisation) cur_frm.reload_doc();
});
