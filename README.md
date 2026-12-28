# Funder Management System

A comprehensive Frappe-based application designed to streamline funder and grant management operations, including budget planning, donor acquisition, engagement tracking, and financial utilization monitoring.


### Main Workspace
![Workspace Overview](.github/workflows/workspace.png)

## Reports
![Report Overview](.github/workflows/report.png)

## Features

- **Budget Planning & Management**
  - Create and manage budget plans with multi-level categorization
  - Track budget breakdown by category and sub-category
  - Manage budget tranches with financial tracking
  - Cashflow dashboard for real-time budget visibility
  - Budget plan templates for standardized planning

- **Donor & Funder Management**
  - Maintain comprehensive donor database
  - Track donor acquisition and lead management
  - Manage grant agreements and grant tranches
  - Monitor grant utilization and expenditure
  - Donor engagement tracking and history

- **Expense & Utilization Tracking**
  - Record and monitor expense items
  - Track utilization records with detailed breakdowns
  - Real-time budget vs. actual reporting
  - Financial year-based expense categorization

- **Permission & Role Management**
  - Domain-based access control
  - Customizable permission management system
  - Role-based access for different modules
  - Automated permission setup for new doctypes

- **Reporting & Analytics**
  - Budget plan reports with comprehensive views
  - Budget breakdown analysis
  - Donor acquisition metrics
  - Financial dashboards and number cards
  - Real-time expense tracking scenarios

- **Compliance & Administration**
  - Engagement checklist management
  - Compliance checklist tracking
  - Organization tools for administrative tasks
  - Module-level permission controls
  - Audit history for all transactions

## Sending expenses to Tally

Expenses are entered in FMS. TallyPrime receives them for accounting, together with the donors and grants they belong to.

| In FMS | In Tally |
|---|---|
| Donor | Ledger, under the group named in Tally Settings |
| Grant Agreement | Cost centre |
| Budget sub-category | Expense ledger |
| Submitted Expense Item | Journal voucher: the expense ledger is debited with the grant as cost centre, and one clearing ledger is credited |

When you pay a bill in Tally, book the payment against the clearing ledger, by default *FMS Expenses Payable*.

1. **Set up once.** In **Tally Settings**, fill in *Send Expenses Dated From*. Nothing is sent while it is empty, and earlier expenses are never sent, so choose a day from which your books do not yet hold these expenses. List the Tally ledger of each budget sub-category under *Ledgers*; a sub-category that is not listed is booked to a ledger named like the sub-category.
2. **Send.** Use one of two ways:
   - The **connector** in [tally-tools](tally-tools/README.md) runs on the Tally computer. It creates missing ledgers and cost centres, adds the vouchers and tells FMS which ones Tally has.
   - Without it, choose *Download Donors, Grants and Ledgers* in Tally Settings and import that file in Tally as masters, with *Ignore Duplicates*. Then choose *Download Expenses for Tally* and import that file under *Import > Transactions*. When Tally reports the vouchers as created, answer *Tally Imported It* in FMS.
3. **See what was sent** in the list **Sent to Tally**.

An expense that is cancelled in FMS after it was sent is followed by a second Journal that reverses the first, on the same date. An amended expense is reversed and sent again with its new values. FMS never changes or deletes a voucher in Tally.

FMS gives out each voucher only until it is marked as sent. With the file, that depends on your answer: FMS offers no further file until you have said whether Tally imported the last one, because the same vouchers imported twice may be doubled in Tally. FMS cannot tell which vouchers of a file Tally took. If Tally created only some of them, correct what it reported and import the same file again before you answer. The connector does not have this limit, because it checks each voucher.

Expense ledgers that already exist in Tally are left as they are. Check that *Cost centres are applicable* is set to Yes on each of them, or Tally may store the voucher without the grant.

This has not been run against TallyPrime yet. Try it on a copy of your company first.

Expenses can also go the other way, from a Tally Day Book into FMS, with the **Tally Import** form. It is not shown on the workspace; open it from the search bar. Use only one direction.

## Installation

### Prerequisites

- [Frappe Bench](https://github.com/frappe/bench) (v15 or later)
- Python 3.10+
- Node.js 18+
- MariaDB 10.6+ or PostgreSQL 13+
- Redis (for caching and job queues)

### Frappe Bench Setup

For detailed instructions on setting up Frappe Bench, refer to the [Frappe Deployment Documentation](https://github.com/T4GC-Official/frappe-deployment-doc.git). This guide provides comprehensive setup instructions for various environments and deployment scenarios.

### Installation Steps

1. **Get the app**

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app funder_management_system https://github.com/your-repo/funder-management-system.git --branch develop
```

2. **Install on your site**

```bash
bench --site $SITE_NAME install-app funder_management_system
```

3. **Run initial setup (optional)**

```bash
bench --site $SITE_NAME migrate
```

4. **Restart and rebuild**

```bash
bench build
bench restart
```

### Configuration

After installation, configure the following:

- Set up user roles and permissions
- Configure domain restrictions if needed
- Create financial years for budget planning
- Set up budget categories and templates
- Configure email notifications for alerts

### Setup for Development

Install development dependencies:

```bash
cd apps/funder_management_system
pip install -e .
```

## Contributing

### Development Setup

This app uses `pre-commit` for code formatting and linting. Please [install pre-commit](https://pre-commit.com/#installation) and enable it for this repository:

```bash
cd apps/funder_management_system
pre-commit install
```

### Running Tests

To run tests locally:

```bash
bench --site $SITE_NAME run-tests --app funder_management_system
```

### Code Standards

- Follow [Frappe Coding Standards](https://frappe.io/docs/user/en/guides/app-development/python-code-style)
- Ensure all tests pass before submitting a PR
- Include docstrings for new functions and classes
- Keep commits atomic and descriptive


## Support

For issues, feature requests, or contributions, please refer to the [project repository](https://github.com/your-repo/funder-management-system).

## License

This project is licensed under the GNU AFFERO GENERAL PUBLIC LICENSE Version 3. See [LICENSE.txt](license.txt) for details.
