import "@testing-library/jest-dom/vitest";
import { useState } from "react";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PlanView, type ForecastTab } from "./PlanView";
import type { AccountType, Category, ConsultingCheck, CorporateTax, DayOff, DayRate, Forecast, ForecastSettings, PlannedItem, SalarySchedule } from "./types";

const apiMock = vi.hoisted(() => vi.fn());
vi.mock("./api", () => ({
  api: apiMock,
  errorMessage: (cause: unknown, fallback: string) => (cause instanceof Error ? cause.message : fallback),
}));

const categories: Category[] = [
  { id: 1, name: "Uncategorized", rule_flow_type: null },
  { id: 41, name: "Consulting income", rule_flow_type: null, is_income: true },
  { id: 42, name: "Corporate tax", rule_flow_type: null },
  { id: 43, name: "VAT", rule_flow_type: null },
  { id: 44, name: "Housing", rule_flow_type: null },
  { id: 45, name: "Travel & meals", rule_flow_type: null },
];
const settings: ForecastSettings = {
  personal_min_balance: "2000.00", business_buffer: "2000.00", payment_delay_months: 1, vat_rate: 21, vat_delay_months: 1,
  vat_day: 15, baseline_months: 6, baseline_weighted: false, one_off_factor: 3, salary_net_percent: 0, reimbursement_delay_days: 30,
  tax_reduced_threshold: "51000.00", tax_reduced_rate: 20, tax_reduced_band: "100000.00", tax_standard_rate: 25,
  tax_base_rate: 3, tax_surcharge_applies: true, tax_profit_excluded: [], loan_start: "2026-01-01", loan_interest_rate: 3.5, loan_interest_auto: false,
  forecast_end_year: 0, buffer_months: [{ year: 2026, months: 3 }], buffer_month_cost: "0.00", dividend_withholding_rate: 25,
  liquidation_reserves: [{ label: "Old", amount: "10000.00", payable: "2027-01-01", rate: 5 }], reserve_share: 0,
  reserve_tax_rate: 10, reserve_wait_years: 3, reserve_payout_rate: 6.5, credit_interest_rate: 6, interest_withholding_rate: 30,
  roles: {
    consulting_income: 41, vat: 43, corporate_tax: 42, salary_business: null, salary_personal: null,
    transfer_business: null, transfer_personal: null, loan_interest_business: null, loan_interest_personal: null,
    reserve_tax: null, reserve_withholding: null,
  },
  closed_categories: { personal: [], business: [44], kids: [] },
  yearly_categories: { personal: [], business: [], kids: [] },
};
const forecast = {
  account_type: "business", today: "2026-10-25",
  accounts: [{ name: "KBC Business", balance: "9000.00", as_of: "2026-10-24" }],
  opening: "9000.00",
  months: [
    { month: "2026-11", flags: ["transfer_short"], lines: [] },
    { month: "2026-12", flags: [], lines: [] },
  ],
  year_ends: [{ year: "2026", closing: "30000.00", low: "29500.00", high: "31800.00" }],
  one_offs: [{ transaction_id: 7, date: "2026-03-02", merchant: "Tax office", category: "Corporate tax", amount: "-8000.00" }],
  assumptions: ["Personal receives 62.5% of the salary, as over the last 12 months."],
  money_plan: [
    {
      year: "2026", closing: "30000.00", month_cost: "4000.00", month_cost_derived: true, target_months: 3, target: "12000.00",
      room: "18000.00", room_net: "13500.00", new_net: null, reserve: "10000.00", loan: "-1500.00", lowest: "9000.00", lowest_month: "2026-03", lowest_months: 2.3,
      dividends_net: "1500.00",
    },
    {
      year: "2027", closing: "11000.00", month_cost: "4000.00", month_cost_derived: false, target_months: 4, target: "16000.00",
      room: "-5000.00", room_net: "-3750.00", new_net: "-17250.00", lowest: "8000.00", lowest_month: "2027-06", lowest_months: 2,
      dividends_net: "0.00",
    },
    {
      year: "2028", closing: "20000.00", month_cost: "4000.00", month_cost_derived: true, target_months: null, target: null,
      room: null, room_net: null, new_net: null, lowest: "7000.00", lowest_month: "2028-01", lowest_months: null, dividends_net: "0.00",
    },
  ],
  backtest: {
    origins: 9, horizons: [{ months: 1, p10: "-120.00", p90: "200.00", mae: "90.00" }],
    baseline: { baseline_months: 6, baseline_weighted: false }, recommended: { baseline_months: 12, baseline_weighted: true },
  },
} as unknown as Forecast;

const planned = (id: number, overrides: Partial<PlannedItem> = {}): PlannedItem => ({
  id, account_type: "business", date: "2026-12-01", amount: "-4500.00", category_id: 42, category: "Corporate tax",
  note: "Tax", linked: null, ...overrides,
});
let plannedItems: PlannedItem[];
let otherPlanned: PlannedItem[];
let salary: SalarySchedule[];
let rates: DayRate[];
let daysOff: DayOff[];
let consulting: ConsultingCheck;
let failure: string | null;
let tax: CorporateTax;
const payoutRoutes = {
  year: "2027", corporate_rate: 25, wait_years: 3, credit_interest_rate: 6,
  routes: [
    { key: "salary", profit_per_1000: "2500.00", tax_share: 60, net_per_euro: 0.4 },
    { key: "dividend", profit_per_1000: "1777.78", tax_share: 43.8, net_per_euro: 0.5625 },
    { key: "reserve", profit_per_1000: "1568.63", tax_share: 36.3, net_per_euro: 0.6375 },
    { key: "existing_reserves", profit_per_1000: "1500.00", tax_share: 33.3, net_per_euro: 0.66 },
    { key: "current_account_interest", profit_per_1000: "1428.57", tax_share: 30, net_per_euro: 0.7 },
  ],
  existing_reserves: { gross: "10000.00", earliest: "2027-01-01", latest: "2029-01-01" },
  threshold: { salary: "51000.00", saving: "2500.00" },
};

beforeEach(() => {
  apiMock.mockReset();
  plannedItems = [planned(5)];
  otherPlanned = [planned(9, { account_type: "personal", date: "2026-12-02", amount: "3000.00", category_id: null, category: null, note: "Dividend" })];
  salary = [{ year: "2026", monthly_amount: "4000.00", last_month: 10, minimum_amount: "0.00" }];
  rates = [{ effective_date: "2026-01-01", rate: "800.00" }];
  daysOff = [{ id: 3, start_date: "2026-12-24", end_date: "2026-12-31", fraction: 1, note: "Christmas", repeat_weeks: 0, repeat_until: null },
    { id: 4, start_date: "2026-01-14", end_date: "2026-01-14", fraction: 0.5, note: "Wednesday", repeat_weeks: 2, repeat_until: null }];
  consulting = {
    months: [
      {
        month: "2026-07", working_days: 22, days_off: 0, days_expected: 22, expected: "21296.00", due: "2026-08-31",
        received: [], days_paid: 0, status: "late", vat: null,
      },
      {
        month: "2026-08", working_days: 21, days_off: 0, days_expected: 21, expected: "20328.00", due: "2026-09-30",
        received: [{ date: "2026-09-30", amount: "18392.00", transaction_id: 5 }], days_paid: 19, status: "differs",
        vat: { expected: "3192.00", due: "2026-10-15", paid: [], status: "missing" },
      },
    ],
    summary: { late: 1, differs: 1, fewer_days: 0, vat_missing: 1 },
  };
  tax = {
    years: [{
      year: "2026", profit: "90000.00", eligible: true, salary: "52000.00", tax: "18000.00",
      breakdown: [{ category: "Consulting income", amount: "100000.00" }, { category: "Tools", amount: "-10000.00" }],
      deadlines: [
        { date: "2026-04-10", prepaid: "1500.00", planned: "0.00", advised: "0.00", past: true },
        { date: "2026-07-10", prepaid: "200.00", planned: "0.00", advised: "0.00", past: true },
        { date: "2026-10-10", prepaid: "0.00", planned: "0.00", advised: "0.00", past: true },
        { date: "2026-12-20", prepaid: "400.00", planned: "4500.00", advised: "23267.00", past: false },
      ],
      prepaid_total: "2100.00", planned_total: "4500.00", surcharge_as_planned: "1015.50", closed: false,
      assumptions: ["All corporate tax paid in 2026 counts as a prepayment for 2026."],
    }, {
      year: "2027", profit: "0.00", eligible: false, salary: "0.00", tax: "0.00", breakdown: [],
      deadlines: [], prepaid_total: "0.00", planned_total: "0.00", surcharge_as_planned: "0.00", closed: false, assumptions: [],
    }],
  };
  failure = null;
  apiMock.mockImplementation(async (url: string, init?: { method?: string }) => {
    if (init?.method && init.method !== "GET" && failure) throw new Error(failure);
    if (url === "/api/forecast/settings") return settings;
    if (url === "/api/forecast/salary") return salary;
    if (url === "/api/forecast/day-rates") return rates;
    if (url === "/api/forecast/days-off") return daysOff;
    if (url === "/api/forecast/consulting") return consulting;
    if (url === "/api/forecast/corporate-tax") return tax;
    if (url === "/api/forecast/payout-routes") return payoutRoutes;
    if (url === "/api/forecast/director-loan") return { start: "2026-01-01", rate: 3.5, balance: "0.00", interest_to_date: "0.00", interest_paid: "0.00", years: [], movements: [], payments: [], notes: [] };
    if (url === "/api/planned?account_type=business") return plannedItems;
    if (url.startsWith("/api/planned?account_type=")) return url.endsWith("personal") ? otherPlanned : [];
    return {};
  });
});

afterEach(cleanup);

/** PlanView with the tab state App would keep. */
function Harness({ initialTab, ...props }: Omit<React.ComponentProps<typeof PlanView>, "categories" | "forecast" | "tab" | "onTabChange"> & { initialTab: ForecastTab; forecast?: Forecast }) {
  const [tab, setTab] = useState<ForecastTab>(initialTab);
  return <PlanView categories={categories} forecast={forecast} tab={tab} onTabChange={setTab} {...props} />;
}
const renderView = async (accountType: AccountType = "business", tab: ForecastTab = "inputs", extra: Record<string, unknown> = {}) => {
  const props = { onChanged: vi.fn(), onNotice: vi.fn(), onError: vi.fn(), onClose: vi.fn() };
  render(<Harness accountType={accountType} initialTab={tab} {...extra} {...props} />);
  // Every tab stays mounted, so the Baselines panel is there even when it is hidden.
  await screen.findByRole("region", { name: "Baselines", hidden: true });
  if (accountType === "business") await screen.findByRole("table", { name: "Planned items", hidden: true });
  return props;
};
const edit = (name: string) => fireEvent.click(screen.getByRole("button", { name: `Edit ${name} settings` }));
const calls = (method: string) => apiMock.mock.calls.filter(([, init]) => init?.method === method);
const section = (name: string) => within(screen.getByRole("region", { name, hidden: true }));

describe("PlanView outlook", () => {
  it("lists the year ends, assumptions, short months and balance dates", async () => {
    await renderView("business", "outlook");
    const outlook = section("Outlook");
    expect(outlook.getByText(/End of 2026/)).toHaveTextContent("€ 30.000,00");
    expect(outlook.getByText(/End of 2026/)).toHaveTextContent("€ 29.500,00 – € 31.800,00");
    expect(outlook.getByText(/Personal receives 62.5%/)).toBeInTheDocument();
    expect(outlook.getByText(/Months with a transfer short/).parentElement).toHaveTextContent("Nov 2026");
    expect(outlook.getByText(/Balances as of/).parentElement).toHaveTextContent("KBC Business 2026-10-24");
  });

  it("shows the sections of an entity, and none that do not apply to Kids", async () => {
    await renderView();
    for (const name of ["Salary", "Consulting", "Balances", "Baselines", "Categories used by the models"]) {
      expect(screen.getByRole("region", { name })).toBeInTheDocument();
    }
    cleanup();
    await renderView("kids");
    for (const name of ["Salary", "Consulting", "Balances", "Categories used by the models"]) {
      expect(screen.queryByRole("region", { name })).not.toBeInTheDocument();
    }
    expect(screen.getByRole("region", { name: "Baselines" })).toBeInTheDocument();
  });
});

describe("PlanView ways to take money out", () => {
  it("lists the routes and the threshold note, only for Business", async () => {
    await renderView("business", "outlook");
    const table = section("Ways to take money out").getByRole("table");
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(6);
    expect(rows[1]).toHaveTextContent("Extra salary");
    expect(rows[1]).toHaveTextContent("€ 2.500,00");
    expect(rows[1]).toHaveTextContent("60.0%");
    expect(rows[3]).toHaveTextContent("New reserve");
    expect(rows[3]).toHaveTextContent("after 3 years");
    expect(rows[4]).toHaveTextContent("from 2027 to 2029");
    expect(rows[4]).toHaveTextContent("€ 10.000,00 gross");
    expect(rows[5]).toHaveTextContent("Interest on what you lent the company");
    expect(rows[5]).toHaveTextContent("€ 1.428,57");
    expect(rows[5]).toHaveTextContent("6% a year of what you lent; more counts as a dividend");
    expect(section("Ways to take money out").getByText(/saves € 2.500,00 a year/)).toBeInTheDocument();
    expect(section("Ways to take money out").getByText(/Social security contributions: 0%|Social security contributions/)).toBeInTheDocument();
    edit("Ways to take money out");
    expect(section("Ways to take money out").getByLabelText("Social security contributions (%)")).toBeInTheDocument();
    expect(section("Ways to take money out").getByLabelText(/^Interest on what you lent the company \(%\)/)).toHaveValue("6");
    expect(section("Ways to take money out").getByLabelText("Withholding on that interest (%)")).toHaveValue("30");
    cleanup();
    await renderView("personal", "outlook");
    expect(screen.queryByRole("region", { name: "Ways to take money out" })).not.toBeInTheDocument();
  });
});

describe("PlanView consulting payments", () => {
  it("lists the months newest first with their status tags and a summary", async () => {
    await renderView("business", "check");
    const consultingSection = section("Consulting payments");
    expect(consultingSection.getByText("1 late, 1 differs, 1 VAT missing")).toBeInTheDocument();
    const rows = within(consultingSection.getByRole("table", { name: "Consulting payments" })).getAllByRole("row").slice(1);
    expect(rows[0]).toHaveTextContent("Aug 2026");
    expect(rows[0]).toHaveTextContent("2026-09-30");
    expect(rows[1]).toHaveTextContent("Jul 2026");
    expect(within(rows[0]).getByText("Differs")).toHaveAttribute("title", expect.stringContaining("2 days fewer than expected, but not a whole or half number of days at the rate"));
    expect(within(rows[0]).getByText("VAT missing")).toBeInTheDocument();
    expect(within(rows[1]).getByText("Late")).toBeInTheDocument();
  });

  it("says all is well when nothing needs attention", async () => {
    consulting = { months: [], summary: { late: 0, differs: 0, fewer_days: 0, vat_missing: 0 } };
    await renderView("business", "check");
    expect(section("Consulting payments").getByText("All payments as expected")).toBeInTheDocument();
    expect(section("Outlook").queryByText(/consulting payment/)).not.toBeInTheDocument();
  });

  it("warns in the outlook about late payments and missing VAT that fell due recently", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-10-26T12:00:00"));
    try {
      await renderView("business", "outlook");
      expect(await section("Outlook").findByText("1 consulting payment late (Jul 2026)")).toBeInTheDocument();
      expect(section("Outlook").getByText("1 VAT payment missing (Aug 2026), or not imported yet")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("leaves older problems to the payments table", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2027-02-01T12:00:00"));  // both fell due more than 60 days before
    try {
      await renderView("business", "check");
      await section("Consulting payments").findByText("1 late, 1 differs, 1 VAT missing");
      expect(section("Outlook").queryByText(/consulting payment late/)).not.toBeInTheDocument();
      expect(section("Outlook").queryByText(/VAT payment missing/)).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("PlanView planned items", () => {
  it("shows a suggested payment and confirms, dismisses and unbooks", async () => {
    plannedItems = [
      planned(5, { status: "overdue", suggestion: { transaction_id: 77, date: "2026-12-03", amount: "-4490.00", merchant: "Tax office", category: "Uncategorized" } }),
      planned(6, { date: "2026-12-10", status: "booked", booked: { transaction_id: 78, date: "2026-12-09", amount: "-4500.00", merchant: "Tax office" } }),
      planned(7, { date: "2027-01-10", status: "upcoming", suggestion: null }),
    ];
    const props = await renderView();
    const table = within(screen.getByRole("table", { name: "Planned items", hidden: true }));
    expect(table.getByText("overdue")).toBeTruthy();
    expect(table.getByText("booked")).toBeTruthy();
    expect(table.getByText(/Paid\? 2026-12-03/)).toBeTruthy();
    fireEvent.click(table.getByRole("button", { name: "Confirm payment of planned item 2026-12-01" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0][0]).toBe("/api/planned/5/booking");
    expect(calls("PUT")[0][1].json).toEqual({ account_type: "business", transaction_id: 77 });
    await waitFor(() => expect(props.onChanged).toHaveBeenCalled());
    fireEvent.click(table.getByRole("button", { name: "Not this transaction for planned item 2026-12-01" }));
    await waitFor(() => expect(calls("POST")).toHaveLength(1));
    expect(calls("POST")[0][0]).toBe("/api/planned/5/dismissals");
    fireEvent.click(table.getByRole("button", { name: "Unbook planned item 2026-12-10" }));
    await waitFor(() => expect(calls("DELETE")).toHaveLength(1));
    expect(calls("DELETE")[0][0]).toBe("/api/planned/6/booking?account_type=business");
  });

  it("adds an item and links it to another entity's", async () => {
    const props = await renderView();
    fireEvent.click(screen.getByRole("button", { name: "Add planned item" }));
    const form = within(screen.getByRole("form", { name: "Add planned item" }));
    fireEvent.change(form.getByLabelText("Date"), { target: { value: "2027-02-01" } });
    fireEvent.change(form.getByLabelText("Amount"), { target: { value: "-1.200,50" } });
    fireEvent.change(form.getByLabelText("Category"), { target: { value: "42" } });
    fireEvent.change(form.getByLabelText("Note"), { target: { value: "Insurance" } });
    fireEvent.change(form.getByLabelText("Linked to"), { target: { value: "9" } });
    apiMock.mockImplementationOnce(async () => planned(6));
    fireEvent.click(form.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("POST")[0][0]).toBe("/api/planned");
    expect(calls("POST")[0][1].json).toEqual({
      account_type: "business", date: "2027-02-01", amount: "-1.200,50", category_id: 42, note: "Insurance",
    });
    expect(calls("PUT")[0][0]).toBe("/api/planned/6/link");
    expect(calls("PUT")[0][1].json).toEqual({ account_type: "business", linked_item_id: 9 });
    await waitFor(() => expect(props.onChanged).toHaveBeenCalled());
  });

  it("edits an item inline and unlinks it", async () => {
    plannedItems = [planned(5, { linked: { id: 9, account_type: "personal", date: "2026-12-02", amount: "3000.00", note: "Dividend" } })];
    await renderView();
    fireEvent.click(screen.getByRole("button", { name: "Edit planned item 2026-12-01" }));
    const form = within(screen.getByRole("form", { name: "Edit planned item" }));
    expect(form.getByLabelText("Linked to")).toHaveValue("9");
    fireEvent.change(form.getByLabelText("Amount"), { target: { value: "-5000" } });
    fireEvent.change(form.getByLabelText("Linked to"), { target: { value: "" } });
    fireEvent.click(form.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls("PATCH")).toHaveLength(1));
    expect(calls("PATCH")[0][0]).toBe("/api/planned/5");
    expect(calls("PATCH")[0][1].json).toMatchObject({ account_type: "business", amount: "-5000", category_id: 42 });
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0][1].json).toEqual({ account_type: "business", linked_item_id: null });
  });

  it("deletes an item", async () => {
    const props = await renderView();
    fireEvent.click(screen.getByRole("button", { name: "Delete planned item 2026-12-01" }));
    await waitFor(() => expect(calls("DELETE")).toHaveLength(1));
    expect(calls("DELETE")[0][0]).toBe("/api/planned/5?account_type=business");
    await waitFor(() => expect(props.onChanged).toHaveBeenCalled());
  });

  it("shows the server's message inside the form", async () => {
    await renderView();
    fireEvent.click(screen.getByRole("button", { name: "Add planned item" }));
    failure = "Invalid date: ";
    const form = within(screen.getByRole("form", { name: "Add planned item" }));
    fireEvent.click(form.getByRole("button", { name: "Save" }));
    expect(await form.findByRole("alert")).toHaveTextContent("Invalid date");
  });

  it("opens the form when the new-item signal rises", async () => {
    const props = { onChanged: vi.fn(), onNotice: vi.fn(), onError: vi.fn(), onClose: vi.fn() };
    const view = (signal: number) => (
      <PlanView accountType="business" categories={categories} forecast={forecast} tab="inputs" newItemSignal={signal} {...props} />
    );
    const { rerender } = render(view(0));
    await screen.findByRole("region", { name: "Planned items" });
    expect(screen.queryByRole("form", { name: "Add planned item" })).not.toBeInTheDocument();
    rerender(view(1));
    expect(screen.getByRole("form", { name: "Add planned item" })).toBeInTheDocument();
  });
});

describe("PlanView salary, consulting and settings", () => {
  it("saves and deletes a salary schedule by year", async () => {
    await renderView();
    fireEvent.change(screen.getByLabelText("Monthly salary 2026"), { target: { value: "4200" } });
    fireEvent.change(screen.getByLabelText("Last month 2026"), { target: { value: "11" } });
    // A saved minimum of 0 shows as empty; one typed in is sent as written.
    expect(screen.getByLabelText("Minimum after 2026's last month")).toHaveValue("");
    fireEvent.change(screen.getByLabelText("Minimum after 2026's last month"), { target: { value: "250,00" } });
    fireEvent.click(screen.getByRole("button", { name: "Save salary 2026" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0][0]).toBe("/api/forecast/salary/2026");
    expect(calls("PUT")[0][1].json).toEqual({ monthly_amount: "4200", last_month: 11, minimum_amount: "250,00" });
    fireEvent.click(screen.getByRole("button", { name: "Delete salary 2026" }));
    await waitFor(() => expect(calls("DELETE")).toHaveLength(1));
    expect(calls("DELETE")[0][0]).toBe("/api/forecast/salary/2026");
  });

  it("adds a salary year and shows the derived net share", async () => {
    await renderView();
    fireEvent.change(screen.getByLabelText("New salary year"), { target: { value: "2027" } });
    fireEvent.change(screen.getByLabelText("New monthly salary"), { target: { value: "4300" } });
    fireEvent.click(screen.getByRole("button", { name: "Add salary year" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0][0]).toBe("/api/forecast/salary/2027");
    expect(calls("PUT")[0][1].json).toEqual({ monthly_amount: "4300", last_month: 12, minimum_amount: null });
    edit("Salary");
    expect(section("Salary").getByText(/currently/)).toHaveTextContent("62.5%");
  });

  it("adds and deletes a day rate and a day off", async () => {
    await renderView();
    fireEvent.change(screen.getByLabelText("New day rate date"), { target: { value: "2027-01-01" } });
    fireEvent.change(screen.getByLabelText("New day rate"), { target: { value: "850" } });
    fireEvent.click(screen.getByRole("button", { name: "Add day rate" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0][0]).toBe("/api/forecast/day-rates/2027-01-01");
    expect(calls("PUT")[0][1].json).toEqual({ rate: "850" });
    fireEvent.click(screen.getByRole("button", { name: "Delete day rate 2026-01-01" }));
    await waitFor(() => expect(calls("DELETE")).toHaveLength(1));
    expect(calls("DELETE")[0][0]).toBe("/api/forecast/day-rates/2026-01-01");

    fireEvent.change(screen.getByLabelText("New day off start"), { target: { value: "2027-04-01" } });
    fireEvent.change(screen.getByLabelText("New day off end"), { target: { value: "2027-04-01" } });
    fireEvent.click(screen.getByLabelText("New day off is half days"));
    expect(screen.getByRole("cell", { name: "Every 2 weeks" })).toBeTruthy();
    expect(screen.queryByLabelText("New day off repeats until")).toBeNull();
    fireEvent.change(screen.getByLabelText("New day off repeats"), { target: { value: "4" } });
    fireEvent.change(screen.getByLabelText("New day off repeats until"), { target: { value: "2027-06-30" } });
    fireEvent.change(screen.getByLabelText("New day off note"), { target: { value: "Dentist" } });
    fireEvent.click(screen.getByRole("button", { name: "Add days off" }));
    await waitFor(() => expect(calls("POST")).toHaveLength(1));
    expect(calls("POST")[0][0]).toBe("/api/forecast/days-off");
    expect(calls("POST")[0][1].json).toEqual({ start_date: "2027-04-01", end_date: "2027-04-01", fraction: 0.5, note: "Dentist", repeat_weeks: 4, repeat_until: "2027-06-30" });
    fireEvent.click(screen.getByRole("button", { name: "Delete days off 2026-12-24" }));
    await waitFor(() => expect(calls("DELETE")).toHaveLength(2));
    expect(calls("DELETE")[1][0]).toBe("/api/forecast/days-off/3");
  });

  it("saves only the settings that changed, and tells App to reload the forecast", async () => {
    const props = await renderView();
    edit("Consulting");
    const consulting = section("Consulting");
    expect(consulting.getByRole("button", { name: "Save" })).toBeDisabled();
    fireEvent.change(consulting.getByLabelText("VAT rate (%)"), { target: { value: "6" } });
    fireEvent.click(consulting.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0][0]).toBe("/api/forecast/settings");
    expect(calls("PUT")[0][1].json).toEqual({ vat_rate: 6 });
    await waitFor(() => expect(props.onChanged).toHaveBeenCalled());
  });

  it("shows the server's message under the section's Save button", async () => {
    await renderView();
    edit("Balances");
    const balances = section("Balances");
    fireEvent.change(balances.getByLabelText(/^Business buffer/), { target: { value: "abc" } });
    failure = "Invalid business buffer: abc";
    fireEvent.click(balances.getByRole("button", { name: "Save" }));
    expect(await balances.findByRole("alert")).toHaveTextContent("Invalid business buffer: abc");
    expect(calls("PUT")[0][1].json).toEqual({ business_buffer: "abc" });
  });

  it("saves the baseline settings and the closed categories of this entity", async () => {
    await renderView();
    edit("Baselines");
    const baselines = section("Baselines");
    // The models' own categories never get a baseline, so they are not offered.
    expect(baselines.queryByLabelText("VAT")).not.toBeInTheDocument();
    const closed = within(baselines.getByRole("group", { name: /Closed categories/ }));
    const yearly = within(baselines.getByRole("group", { name: /Yearly categories/ }));
    expect(closed.getByLabelText("Housing")).toBeChecked();
    expect(yearly.getByLabelText("Housing")).not.toBeChecked();
    fireEvent.click(closed.getByLabelText("Housing"));
    fireEvent.click(closed.getByLabelText("Travel & meals"));
    fireEvent.click(yearly.getByLabelText("Travel & meals"));
    fireEvent.click(baselines.getByLabelText(/Weighted/));
    fireEvent.click(baselines.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0][1].json).toEqual({
      baseline_weighted: true, closed_categories: { business: [45] }, yearly_categories: { business: [45] },
    });
  });

  it("lists the one-offs and the backtest", async () => {
    await renderView("business", "check");
    const baselines = section("Backtest and one-offs");
    expect(baselines.getByRole("table", { name: "One-offs" })).toHaveTextContent("Tax office");
    expect(baselines.getByLabelText("Backtest")).toHaveTextContent("9 origins; recommended 12 months, weighted; p10 to p90 1 mo −€120 to €200");
  });

  it("keeps the category roles closed until Edit, then saves a changed role", async () => {
    await renderView();
    expect(screen.queryByLabelText("VAT", { selector: "select" })).not.toBeInTheDocument();
    expect(section("Categories used by the models").getByText("3 of 8 categories set")).toBeInTheDocument();
    edit("model categories");
    const roles = section("Categories used by the models");
    fireEvent.change(roles.getByLabelText("Corporate tax"), { target: { value: "" } });
    fireEvent.click(roles.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0][1].json).toEqual({ roles: { corporate_tax: null } });
  });
});

describe("PlanView corporate tax", () => {
  it("shows the estimate, the deadlines and the surcharge, with the breakdown collapsed", async () => {
    await renderView("business", "outlook");
    const tax = section("Corporate tax");
    const year = within(tax.getByRole("group", { name: "Corporate tax 2026" }));
    expect(year.getByText(/Reduced rate: remuneration € 52\.000,00 ≥ € 51\.000,00/)).toBeInTheDocument();
    expect(year.getByText(/Estimated tax/).parentElement).toHaveTextContent("€ 18.000,00");
    expect(year.queryByRole("table", { name: "Profit breakdown 2026" })).not.toBeInTheDocument();
    fireEvent.click(year.getByRole("button", { name: /Show the profit breakdown/ }));
    expect(year.getByRole("table", { name: "Profit breakdown 2026" })).toHaveTextContent("Consulting income");
    const rows = within(year.getByRole("table", { name: "Prepayments 2026" })).getAllByRole("row");
    expect(rows[1]).toHaveClass("tax-past");
    expect(rows[4]).toHaveTextContent("2026-12-20");
    expect(rows[4]).toHaveTextContent("€ 23.267,00");
    expect(year.getByText(/Surcharge as planned/)).toHaveClass("plan-warning");
    expect(tax.getByRole("group", { name: "Corporate tax 2027" })).toBeInTheDocument();
  });

  it("is not shown for Personal", async () => {
    await renderView("personal", "outlook");
    expect(screen.queryByRole("region", { name: "Corporate tax" })).not.toBeInTheDocument();
  });

  it("saves the tax rules", async () => {
    await renderView("business", "outlook");
    edit("Corporate tax");
    const rules = section("Corporate tax");
    fireEvent.change(rules.getByLabelText(/Base rate for prepayments/), { target: { value: "3.5" } });
    fireEvent.click(rules.getByLabelText("The surcharge applies"));
    fireEvent.click(rules.getByLabelText("Housing"));
    fireEvent.click(rules.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0][1].json).toEqual({ tax_base_rate: 3.5, tax_surcharge_applies: false, tax_profit_excluded: [44] });
  });

  it("saves the rules for the profit as booked", async () => {
    await renderView("business", "outlook");
    edit("Corporate tax");
    const rules = section("Corporate tax");
    fireEvent.click(rules.getByRole("button", { name: "Add category" }));
    fireEvent.change(rules.getByLabelText("Category"), { target: { value: "44" } });
    fireEvent.change(rules.getByLabelText("VAT recovered (%)"), { target: { value: "50" } });
    fireEvent.click(rules.getAllByRole("button", { name: "Add year" }).at(-1)!);
    fireEvent.change(rules.getByLabelText("Year"), { target: { value: "2026" } });
    fireEvent.change(rules.getByLabelText("Depreciation"), { target: { value: "16.000,00" } });
    fireEvent.change(rules.getByLabelText("Benefits in kind"), { target: { value: "6000" } });
    fireEvent.click(rules.getByLabelText(/Count by the month earned/));
    fireEvent.click(rules.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0][1].json).toEqual({
      tax_vat_recovered: { 44: 50 },
      tax_depreciation: { 2026: "16.000,00" }, tax_loan_interest: {}, tax_benefits_in_kind: { 2026: "6000" }, tax_disallowed: {},
      tax_gross_remuneration: {},
      tax_by_month_earned: true,
    });
  });

  it("refuses a year listed twice in the amounts as booked, keeping what was typed", async () => {
    await renderView("business", "outlook");
    edit("Corporate tax");
    const rules = section("Corporate tax");
    const addYear = () => fireEvent.click(rules.getAllByRole("button", { name: "Add year" }).at(-1)!);
    addYear();
    addYear();
    rules.getAllByLabelText("Year").forEach((input) => fireEvent.change(input, { target: { value: "2026" } }));
    fireEvent.click(rules.getByRole("button", { name: "Save" }));
    expect(await rules.findByRole("alert")).toHaveTextContent("2026 is listed twice");
    expect(calls("PUT")).toHaveLength(0);
    expect(rules.getAllByLabelText("Year").map((input) => (input as HTMLInputElement).value)).toEqual(["2026", "2026"]);
  });

  it("asks before replacing the planned items, then applies the advice", async () => {
    await renderView("business", "outlook");
    const tax = section("Corporate tax");
    fireEvent.click(tax.getByRole("button", { name: "Use advice for 2026" }));
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByText(/2026-12-01 · -€ 4\.500,00 · Tax/)).toBeInTheDocument();
    expect(dialog.getByText(/2026-12-20 · -€ 23\.267,00/)).toBeInTheDocument();
    expect(calls("POST")).toHaveLength(0);
    fireEvent.click(dialog.getByRole("button", { name: "Replace planned items" }));
    await waitFor(() => expect(calls("POST")).toHaveLength(1));
    expect(calls("POST")[0][0]).toBe("/api/forecast/corporate-tax/2026/apply");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("cancels without applying", async () => {
    await renderView("business", "outlook");
    fireEvent.click(section("Corporate tax").getByRole("button", { name: "Use advice for 2026" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(calls("POST")).toHaveLength(0);
  });

  it("sends the automatic interest setting from the loan rules", async () => {
    await renderView("business", "outlook");
    edit("Director loan");
    const loan = section("Director loan");
    fireEvent.click(loan.getByLabelText("Plan the interest automatically each 31 December"));
    fireEvent.click(loan.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0][1].json).toEqual({ loan_interest_auto: true });
  });

  it("shows the director loan and saves only the changed loan rules", async () => {
    await renderView("business", "outlook");
    edit("Director loan");
    const loan = section("Director loan");
    fireEvent.change(loan.getByLabelText(/Interest rate/), { target: { value: "4" } });
    fireEvent.click(loan.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0][1].json).toEqual({ loan_interest_rate: 4 });
  });

  it("shows the director loan and saves only the changed loan rules", async () => {
    await renderView("business", "outlook");
    edit("Director loan");
    const loan = section("Director loan");
    fireEvent.change(loan.getByLabelText(/Interest rate/), { target: { value: "4" } });
    fireEvent.click(loan.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0][1].json).toEqual({ loan_interest_rate: 4 });
  });
});

describe("PlanView money plan", () => {
  it("shows a row per year with room in the negative style and dashes without a target", async () => {
    await renderView("business", "outlook");
    const rows = within(screen.getByRole("table", { name: "Money plan" })).getAllByRole("row");
    expect(rows).toHaveLength(4);
    const first = within(rows[1]).getAllByRole("cell");
    expect(first[0]).toHaveTextContent("2026");
    expect(first[2]).toHaveTextContent("3 months of € 4.000,00, derived");
    expect(first[3]).toHaveClass("positive");
    const second = within(rows[2]).getAllByRole("cell");
    expect(second[2]).toHaveTextContent("fixed");
    expect(second[3]).toHaveClass("negative");
    expect(second[8]).toHaveTextContent("2 months");
    expect(first[6]).toHaveTextContent("10.000,00");
    expect(first[7]).toHaveTextContent("1.500,00");
    expect(within(rows[3]).getAllByRole("cell")[2]).toHaveTextContent("—");
  });

  it("is not shown for Personal", async () => {
    await renderView("personal", "outlook");
    expect(screen.queryByRole("region", { name: "Money plan" })).toBeNull();
  });

  it("saves the buffer targets, the fixed month cost and the withholding rate together", async () => {
    await renderView("business", "outlook");
    edit("Money plan");
    const money = section("Money plan");
    fireEvent.change(money.getByLabelText("Months of costs"), { target: { value: "4" } });
    fireEvent.click(money.getByRole("button", { name: "Add year" }));
    const years = money.getAllByLabelText("From year");
    fireEvent.change(years[1], { target: { value: "2028" } });
    fireEvent.change(money.getAllByLabelText("Months of costs")[1], { target: { value: "5" } });
    fireEvent.change(money.getByLabelText(/Fixed month of costs/), { target: { value: "" } });
    fireEvent.change(money.getByLabelText(/Fixed month of costs/), { target: { value: "3500" } });
    fireEvent.change(money.getByLabelText("Dividend withholding (%)"), { target: { value: "30" } });
    fireEvent.click(money.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0][1].json).toEqual({
      buffer_months: [{ year: 2026, months: 4 }, { year: 2028, months: 5 }], buffer_month_cost: "3500", dividend_withholding_rate: 30,
    });
  });

  it("edits the reserves and sends them with the reserve settings", async () => {
    await renderView("business", "outlook");
    edit("Money plan");
    const money = section("Money plan");
    expect(money.getByLabelText("Label")).toHaveValue("Old");
    fireEvent.change(money.getByLabelText("Amount"), { target: { value: "12000" } });
    fireEvent.click(money.getByRole("button", { name: "Add reserve" }));
    fireEvent.change(money.getAllByLabelText("Label")[1], { target: { value: "New" } });
    fireEvent.change(money.getAllByLabelText("Amount")[1], { target: { value: "500" } });
    fireEvent.change(money.getAllByLabelText("Payable from")[1], { target: { value: "2030-01-01" } });
    fireEvent.change(money.getByLabelText(/New reserve \(%/), { target: { value: "50" } });
    fireEvent.click(money.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0][1].json).toEqual({
      liquidation_reserves: [
        { label: "Old", amount: "12000", payable: "2027-01-01", rate: 5 },
        { label: "New", amount: "500", payable: "2030-01-01", rate: 9.8 },
      ],
      reserve_share: 50,
    });
  });

  it("sends the forecast end year from the baseline settings", async () => {
    await renderView();
    edit("Baselines");
    const year = new Date().getFullYear() + 3;
    fireEvent.change(section("Baselines").getByLabelText("Forecast to"), { target: { value: String(year) } });
    fireEvent.click(section("Baselines").getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    expect(calls("PUT")[0][1].json).toEqual({ forecast_end_year: year });
  });
});

describe("PlanView dividend purchases", () => {
  it("offers Paid by dividend for Personal only and sends it", async () => {
    await renderView("personal");
    fireEvent.click(screen.getByRole("button", { name: "Add planned item" }));
    const form = within(screen.getByRole("form", { name: "Add planned item" }));
    fireEvent.change(form.getByLabelText("Date"), { target: { value: "2027-05-01" } });
    fireEvent.change(form.getByLabelText("Amount"), { target: { value: "-1500" } });
    fireEvent.click(form.getByLabelText("Paid by dividend"));
    fireEvent.click(form.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls("POST")).toHaveLength(1));
    expect(calls("POST")[0][1].json).toMatchObject({ account_type: "personal", amount: "-1500", paid_by_dividend: true });
  });

  it("does not offer it for Business", async () => {
    await renderView();
    fireEvent.click(screen.getByRole("button", { name: "Add planned item" }));
    expect(screen.queryByLabelText("Paid by dividend")).toBeNull();
  });

  it("tags dividend lines, hides their link and asks before deleting", async () => {
    plannedItems = [planned(5, { dividend_group: 4, paid_by_dividend: true, note: "Camera" })];
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    await renderView();
    expect(screen.getByText("dividend")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Edit planned item 2026-12-01" }));
    expect(screen.queryByLabelText("Linked to")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete planned item 2026-12-01" }));
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining("three lines"));
    expect(calls("DELETE")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Delete planned item 2026-12-01" }));
    await waitFor(() => expect(calls("DELETE")).toHaveLength(1));
    confirm.mockRestore();
  });
});

describe("PlanView tabs and summary", () => {
  const withClosings = {
    ...forecast,
    months: [
      { month: "2026-11", flags: ["transfer_short"], lines: [], closing: "12000.00" },
      { month: "2026-12", flags: [], lines: [], closing: "8000.00" },
      { month: "2027-01", flags: [], lines: [], closing: "20000.00" },
    ],
  } as unknown as Forecast;
  const renderWith = async (props: Record<string, unknown> = {}, tab: ForecastTab = "outlook") => {
    const rest = { onChanged: vi.fn(), onNotice: vi.fn(), onError: vi.fn(), onClose: vi.fn() };
    render(<Harness accountType="business" initialTab={tab} forecast={withClosings} {...rest} {...props} />);
    await screen.findByRole("region", { name: "Baselines", hidden: true });
  };

  it("shows each tab's panels and hides the others", async () => {
    await renderWith();
    expect(screen.getByRole("tab", { name: /Outlook/ })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("region", { name: "Money plan" })).toBeVisible();
    expect(screen.queryByRole("region", { name: "Planned items" })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Consulting payments" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /Check/ }));
    expect(screen.getByRole("region", { name: "Consulting payments" })).toBeVisible();
    expect(screen.getByRole("region", { name: "Backtest and one-offs" })).toBeVisible();
    expect(screen.queryByRole("region", { name: "Money plan" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /Inputs/ }));
    for (const name of ["Planned items", "Salary", "Consulting", "Balances", "Baselines", "Categories used by the models"]) {
      expect(screen.getByRole("region", { name })).toBeVisible();
    }
  });

  it("summarizes the year end, the lowest month and the room above the buffer", async () => {
    await renderWith({}, "check");
    const summary = within(screen.getByRole("region", { name: "Forecast summary" }));
    expect(summary.getByRole("button", { name: /End of 2026/ })).toHaveTextContent("€ 30.000,00");
    expect(summary.getByRole("button", { name: /Lowest point/ })).toHaveTextContent("€ 8.000,00");
    expect(summary.getByRole("button", { name: /Lowest point/ })).toHaveTextContent("Dec 2026");
    expect(summary.getByRole("button", { name: /Room above the buffer/ })).toHaveTextContent("€ 18.000,00");
    fireEvent.click(summary.getByRole("button", { name: /Room above the buffer/ }));
    expect(screen.getByRole("tab", { name: /Outlook/ })).toHaveAttribute("aria-selected", "true");
  });

  it("hides the room tile for Personal and when the money plan has none", async () => {
    await renderWith({ accountType: "personal" });
    expect(screen.queryByRole("button", { name: /Room above the buffer/ })).not.toBeInTheDocument();
  });

  it("lists what needs attention and counts it on the tabs", async () => {
    await renderWith({ recurringCandidates: 2 });
    const attention = within(screen.getByLabelText("Needs attention"));
    expect(attention.getByRole("button", { name: "1 month with a transfer short" })).toBeInTheDocument();
    expect(attention.getByRole("button", { name: "2 suggested recurring payments to decide" })).toBeInTheDocument();
    await waitFor(() => expect(attention.getByRole("button", { name: /consulting payments late, differing or without VAT/ })).toBeInTheDocument());
    expect(screen.getByRole("tab", { name: /Outlook/ })).toHaveTextContent("1");
    expect(screen.getByRole("tab", { name: /Check/ })).toHaveTextContent("3");
    expect(screen.getByRole("tab", { name: /Inputs/ })).toHaveTextContent("2");
    fireEvent.click(attention.getByRole("button", { name: "2 suggested recurring payments to decide" }));
    expect(screen.getByRole("tab", { name: /Inputs/ })).toHaveAttribute("aria-selected", "true");
  });

  it("flags a balance more than 31 days old, and says Nothing when all is well", async () => {
    consulting = { months: [], summary: { late: 0, differs: 0, fewer_days: 0, vat_missing: 0 } };
    const stale = {
      ...withClosings,
      months: withClosings.months.map((month) => ({ ...month, flags: [] })),
      accounts: [{ name: "KBC Business", balance: "9000.00", as_of: "2026-08-01" }],
    } as unknown as Forecast;
    await renderWith({ forecast: stale });
    expect(within(screen.getByLabelText("Needs attention")).getByRole("button", { name: "1 balance more than 31 days old" })).toBeInTheDocument();
    cleanup();
    await renderWith({ forecast: { ...stale, accounts: [] } });
    expect(within(screen.getByLabelText("Needs attention")).getByText("Nothing")).toBeInTheDocument();
  });
});

describe("PlanView settings sections", () => {
  it("shows a summary, opens with Edit, closes with Cancel and after Save", async () => {
    const props = await renderView();
    const balances = section("Balances");
    expect(balances.getByText(/Personal minimum balance: € 2\.000,00/)).toBeInTheDocument();
    expect(balances.getByText(/Reimbursement delay: 30 days/)).toBeInTheDocument();
    expect(balances.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
    edit("Balances");
    fireEvent.change(balances.getByLabelText(/^Business buffer/), { target: { value: "3000" } });
    fireEvent.click(balances.getByRole("button", { name: "Cancel" }));
    expect(balances.queryByRole("button", { name: "Save" })).not.toBeInTheDocument();
    edit("Balances");
    expect(balances.getByLabelText(/^Business buffer/)).toHaveValue("2000.00");
    fireEvent.change(balances.getByLabelText(/^Business buffer/), { target: { value: "3000" } });
    fireEvent.click(balances.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls("PUT")).toHaveLength(1));
    await waitFor(() => expect(balances.queryByRole("button", { name: "Save" })).not.toBeInTheDocument());
    expect(props.onNotice).toHaveBeenCalledWith("Saved the settings.");
  });

  it("summarizes lists as counts", async () => {
    await renderView();
    expect(section("Baselines").getByText(/1 closed category · 0 yearly categories/)).toBeInTheDocument();
  });
});
