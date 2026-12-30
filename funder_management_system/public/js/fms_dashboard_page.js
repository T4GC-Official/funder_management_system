// Shared behaviour of the FMS dashboard pages: Fundraising, Cashflow and Donor Acquisition.
//
// Each page passes in its title, buttons, card method and list of charts. The year filter,
// the cards, the charts and the reloading all live here, so a fix is made once for all three.
//
// This file reaches the pages through the `page_js` hook, which appends it to each page's
// own script. It is therefore always the same version as the page that uses it.

frappe.provide("frappe.fms");

frappe.fms.DASHBOARD_REPORTS = [
	{ label: "Budget vs Utilisation Report", report: "Budget vs Utilisation Report" },
	{ label: "Donation vs Utilisation Report", report: "Donation vs Utilisation Report" },
	{ label: "Budget Plan Report", report: "Budget Plan Report" },
];

// The chart library calls a tooltip formatter with the value and the details of its dataset.
// Frappe's formatter reads a second argument as the country, so it must only get the value.
// While a chart is first being drawn the value can also be missing.
frappe.fms.format_chart_number = function (value) {
	if (value === undefined || value === null) {
		return "";
	}
	return frappe.utils.format_chart_axis_number(value);
};

frappe.fms.DashboardPage = class DashboardPage {
	constructor(wrapper, config) {
		this.config = config;
		this.charts = [];
		this.load_count = 0;
		this.has_loaded = false;
		this.loaded_years = "";

		this.page = frappe.ui.make_app_page({
			parent: wrapper,
			title: config.title,
			single_column: true,
		});

		this.make_actions();
		this.make_layout();
		this.load_financial_years();
	}

	make_actions() {
		const primary = this.config.primary_action;

		this.page.set_secondary_action("Refresh", () => this.generate());
		this.page.set_primary_action(primary.label, () => frappe.set_route(...primary.route));

		frappe.fms.DASHBOARD_REPORTS.forEach(({ label, report }) => {
			this.page.add_inner_button(label, () => this.open_report(report), "Visit Reports");
		});

		// Only this page's buttons: other open pages keep their own look.
		this.page.page_actions.find(".btn-secondary").addClass("btn-custom-refresh");
		this.page.page_actions.find(".btn-primary").addClass("btn-custom-leads");
	}

	// A report opens on the year this dashboard is showing. The reports take one year, so
	// with several years picked here, or none, the report opens on the current year. The
	// year is always sent: a report that is already open would otherwise keep the year it
	// was last given. A report with no year filter ignores it.
	open_report(report) {
		const years = this.selected_years();
		frappe.route_options = {
			financial_year:
				years.length === 1 ? years[0] : frappe.fms.reports.current_financial_year(),
		};
		frappe.set_route("query-report", report);
	}

	make_layout() {
		// Elements are found through this page's own wrapper, never by a page-wide id:
		// Frappe keeps every visited page in the document, so ids would clash between dashboards.
		this.content = $('<div style="padding-left: 30px;"></div>').appendTo(this.page.body);

		// There is no button to press after picking a year: the figures follow the filter.
		this.filter_area = $(`
			<div class="filter-cards-wrapper mt-1 mb-4">
				<div class="card no-border no-shadow">
					<div class="card-body">
						<div class="row align-items-end">
							<div class="col-md-4">
								<div class="fms-financial-year-field"></div>
							</div>
							<div class="col-md-6 mb-4 text-muted small fms-dashboard-filter-note"></div>
						</div>
					</div>
				</div>
			</div>
		`).appendTo(this.content);
		this.filter_area
			.find(".fms-dashboard-filter-note")
			.text(__("The figures follow the year. Refresh reads them again."));

		this.empty_area = $('<p class="text-muted fms-dashboard-empty mb-4"></p>')
			.text(__("Select a financial year to see the figures."))
			.hide()
			.appendTo(this.content);

		this.cards_area = $('<div class="number-cards-wrapper mb-4"></div>').appendTo(
			this.content
		);
		this.charts_area = $('<div class="fms-charts-wrapper row mb-4"></div>').appendTo(
			this.content
		);
	}

	load_financial_years() {
		Promise.all([
			// limit 0 = every year. The default would stop at 20 and drop the rest.
			frappe.db.get_list("Financial Year", {
				fields: ["name"],
				limit: 0,
				order_by: "name desc",
			}),
			frappe.xcall("funder_management_system.utils.get_current_financial_year"),
		]).then(([years, current_year]) => {
			const year_names = (years || []).map((year) => year.name);
			this.make_year_control(year_names);

			if (current_year && year_names.includes(current_year)) {
				this.year_control.set_value([current_year]);
				// The control needs a moment to take the value before it can be read back.
				setTimeout(() => this.generate(), 300);
			}
		});
	}

	make_year_control(year_names) {
		this.year_control = frappe.ui.form.make_control({
			parent: this.filter_area.find(".fms-financial-year-field"),
			df: {
				label: "Financial Year",
				fieldtype: "MultiSelectPills",
				fieldname: "financial_year",
				options: year_names,
				placeholder: "Click here to select more Financial Years",
			},
			render_input: true,
		});

		// A year can be picked from the list, removed by its cross or removed with Backspace.
		// The control redraws its years as it handles each of these, so the cross that was
		// clicked is gone by the time the click gets here: any click or key in the control is
		// taken as a possible change, and years_changed() looks at what is picked now.
		// The control needs a moment to take the value.
		this.year_control.$wrapper.on("click keyup awesomplete-selectcomplete", () => {
			setTimeout(() => this.years_changed(), 100);
		});
	}

	// Loads the figures again when the years picked are not the years on screen.
	years_changed() {
		const years = this.selected_years();
		if (years.join("|") === this.loaded_years) {
			return;
		}
		if (!years.length) {
			this.load_count += 1;
			this.loaded_years = "";
			this.clear();
			this.empty_area.show();
			return;
		}
		this.generate();
	}

	selected_years() {
		return (this.year_control && this.year_control.get_value()) || [];
	}

	generate() {
		const years = this.selected_years();

		if (!years.length) {
			frappe.msgprint(__("Please select at least one Financial Year"));
			return;
		}

		// A reply that arrives after a newer load has started is ignored.
		this.load_count += 1;
		this.has_loaded = true;
		this.loaded_years = years.join("|");

		this.empty_area.hide();
		this.clear();
		this.load_cards(years, this.load_count);
		this.load_charts(years, this.load_count);
	}

	// Called every time the page is shown. The first time, the page loads itself once the
	// year filter is ready; after that, coming back to the page fetches fresh figures.
	refresh_on_show() {
		if (this.has_loaded && this.selected_years().length) {
			this.generate();
		}
	}

	clear() {
		// Each chart watches its box for resizing until it is told to stop.
		this.charts.forEach((chart) => chart.destroy && chart.destroy());
		this.charts = [];

		this.cards_area.empty();
		this.charts_area.empty();
	}

	load_cards(years, load_count) {
		frappe.call({
			method: this.config.cards_method,
			args: { financial_years: years },
			callback: (r) => {
				if (load_count !== this.load_count || !r.message) {
					return;
				}
				this.cards_area.html(
					frappe.render_template(this.config.cards_template, { cards: r.message })
				);
			},
		});
	}

	load_charts(years, load_count) {
		this.config.charts.forEach((chart, index) => {
			const box = $('<div class="dashboard-chart-box">Loading chart...</div>')
				.attr("id", `${this.config.chart_id_prefix}-${index + 1}`)
				.addClass(this.config.chart_box_class || "");

			$('<div class="mb-4"></div>')
				.addClass(this.config.chart_column_class || "col-md-6")
				.append(box)
				.appendTo(this.charts_area);

			frappe.call({
				method: chart.method,
				args: { financial_years: years },
				callback: (r) => {
					if (load_count !== this.load_count) {
						return;
					}
					if (chart.type === "bar-list") {
						this.draw_bar_list(box, chart, r.message, years);
					} else {
						this.draw_chart(box, chart, r.message);
					}
				},
			});
		});
	}

	draw_chart(box, chart, data) {
		if (!data || !data.labels || !data.labels.length) {
			box.empty().append(
				$('<p class="text-muted"></p>').text(`No data available for ${chart.title}.`)
			);
			return;
		}

		const options = {
			title: chart.title,
			data: { labels: data.labels, datasets: data.datasets },
			type: chart.type,
			height: 300,
			colors: chart.colors,
		};

		if (this.config.shorten_numbers) {
			options.axisOptions = {
				yAxisMode: "tick",
				xAxisMode: "tick",
				shortenYAxisNumbers: true,
				numberFormatter: frappe.utils.format_chart_axis_number,
			};
			options.tooltipOptions = {
				formatTooltipY: frappe.fms.format_chart_number,
			};
		}

		// A pie or donut starts its opening animation at once, and for that moment the chart
		// library holds a copy of the drawing in place of the real one. Its first check of the
		// box size then fails to redraw and raises an error in the browser. Drawn without
		// the opening animation, there is no copy to collide with.
		if (["pie", "donut"].includes(chart.type)) {
			options.disableEntryAnimation = 1;
		}

		this.charts.push(new frappe.Chart(box.get(0), options));
	}

	// One series as a list of bars: a name, a bar and a number on each line. It reads in the
	// order the server sends, so a ranking or the steps of a pipeline stay in their order, and
	// long names are not cut off as they are under the columns of a chart.
	//
	// With `chart.link` each line opens the list of the records it counts:
	//   { doctype, field, years_field }   field may be "Child DocType.fieldname"
	draw_bar_list(box, chart, data, years) {
		const values = (data && data.datasets && data.datasets[0] && data.datasets[0].values) || [];
		const labels = (data && data.labels) || [];
		const keys = (data && data.keys) || labels;

		box.empty().addClass("fms-bar-list-box");
		$('<div class="fms-bar-list-title"></div>').text(chart.title).appendTo(box);
		if (chart.subtitle) {
			$('<div class="fms-bar-list-subtitle"></div>').text(chart.subtitle).appendTo(box);
		}

		if (!labels.length || !values.some((value) => value > 0)) {
			$('<p class="text-muted fms-bar-list-none"></p>')
				.text(__("No leads to show for this selection."))
				.appendTo(box);
			return;
		}

		const largest = Math.max(...values, 1);
		const list = $('<div class="fms-bar-list" role="list"></div>').appendTo(box);

		labels.forEach((label, index) => {
			const value = values[index] || 0;
			const can_open = chart.link && value > 0;
			const row = $(can_open ? '<a href="#" role="listitem"></a>' : '<div role="listitem"></div>')
				.addClass("fms-bar-row")
				.appendTo(list);

			$('<span class="fms-bar-name"></span>').text(label).attr("title", label).appendTo(row);
			// The number sits at the end of its bar. The longest bar leaves room for it.
			$('<span class="fms-bar-area"></span>')
				.append(
					$('<span class="fms-bar-fill"></span>').css(
						"width",
						`calc((100% - 44px) * ${value / largest})`
					)
				)
				.append($('<span class="fms-bar-value"></span>').text(value))
				.appendTo(row);

			if (can_open) {
				row.attr("title", __("Open these leads in the list")).on("click", (e) => {
					e.preventDefault();
					this.open_list(chart.link, keys[index], years);
				});
			}
		});

		if (chart.link) {
			$('<div class="fms-bar-list-note"></div>')
				.text(__("Select a bar to open those leads in the list."))
				.appendTo(box);
		}
	}

	open_list(link, key, years) {
		const filters = { [link.field]: key === null || key === undefined ? ["is", "not set"] : key };
		if (link.years_field) {
			filters[link.years_field] = ["in", years];
		}
		frappe.set_route("List", link.doctype, filters);
	}
};
