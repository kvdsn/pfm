import "@testing-library/jest-dom/vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ChildSupportSection } from "./ChildSupportSection";
import type { ChildSupport } from "./types";

const apiMock = vi.hoisted(() => vi.fn());
vi.mock("./api", () => ({
  api: apiMock,
  errorMessage: (cause: unknown, fallback: string) => (cause instanceof Error ? cause.message : fallback),
}));

const TODAY = "2026-10-25";

const payees: ChildSupport["payees"] = [
  {
    id: 1, label: "Co-parent", recurring_item_id: 11,
    linked: { id: 11, merchant: "Co-parent", kind: "transfer", cadence: "monthly" },
  },
  { id: 2, label: "Common account", recurring_item_id: null, linked: null },
];
const bases: ChildSupport["bases"] = [
  { id: 5, payee_id: 1, label: "Co-parent", start_month: "2026-01", amount: "250.00", reference_month: "2025-12", index_every: 1, note: "" },
  { id: 6, payee_id: 2, label: "Common account", start_month: "2026-01", amount: "120.00", reference_month: "2025-12", index_every: 1, note: "" },
];
const month = (overrides: Partial<ChildSupport["months"][number]>): ChildSupport["months"][number] => ({
  month: "2026-10", index_month: "2026-09", index: 114.5, estimated: false,
  rows: [
    { payee_id: 1, amount: 25000, base_id: 5, indexed: null, extras: [], index_month: null, state: "ok", missing_month: null },
    { payee_id: 2, amount: 12000, base_id: 6, indexed: null, extras: [], index_month: null, state: "ok", missing_month: null },
  ],
  total: 37000,
  actual: [{ payee_id: 1, expected: "250.00", actual: "0.00", difference: "-250.00", flag: "unpaid" }],
  ...overrides,
});
let data: ChildSupport;
const recurringItems = [
  { id: 11, merchant: "Co-parent", kind: "transfer", cadence: "monthly", status: "confirmed", amount: "-250.00" },
];

beforeEach(() => {
  apiMock.mockReset();
  data = {
    payees, bases, extras: [], start: "2026-09", end: "2027-12",
    latest_index_month: "2026-09", latest_index_value: 114.5, trend: 0.0315, index_state: "ok",
    months: [
      month({
        month: "2026-09", index_month: "2026-08", index: 114, total: 37000,
        actual: [{ payee_id: 1, expected: "250.00", actual: "251.10", difference: "1.10", flag: "differs" }],
      }),
      month({}),
      month({
        month: "2026-11", index_month: "2026-10", index: 115.03, estimated: true, actual: null,
        rows: [
          { payee_id: 1, amount: 25100, base_id: 5, indexed: null, extras: [], index_month: null, state: "ok", missing_month: null },
          { payee_id: 2, amount: 12057, base_id: 6, indexed: null, extras: [], index_month: null, state: "ok", missing_month: null },
        ],
        total: 37157,
      }),
    ],
  };
  apiMock.mockImplementation(async (url: string, init?: { method?: string }) => {
    if (url === "/api/child-support" && !init?.method) return data;
    if (url === "/api/recurring?account_type=personal") return { items: recurringItems };
    if (url === "/api/health-index/refresh" && init?.method === "POST") {
      return { added: 2, changed: 0, latest_month: "2026-10", latest_value: 115.03 };
    }
    return {};
  });
});
afterEach(cleanup);

const renderSection = async () => {
  const props = { onChanged: vi.fn(), onNotice: vi.fn() };
  render(<ChildSupportSection today={TODAY} {...props} />);
  await screen.findByLabelText("Child support this month");
  return props;
};
const calls = (method: string) => apiMock.mock.calls.filter(([, init]) => init?.method === method);

describe("ChildSupportSection", () => {
  it("shows this month's amounts per payee, the total and the latest health index", async () => {
    const { onChanged } = await renderSection();
    const summary = screen.getByLabelText("Child support this month");
    expect(summary).toHaveTextContent("Oct 2026:");
    expect(summary).toHaveTextContent("Co-parent € 250,00");
    expect(summary).toHaveTextContent("Common account € 120,00");
    expect(summary).toHaveTextContent("Total € 370,00");
    const index = screen.getByLabelText("Child support health index");
    expect(index).toHaveTextContent("Sep 2026");
    expect(index).toHaveTextContent("114.50");
    expect(screen.getByText(/without a linked recurring payment show here but don't change the forecast/i)).toBeInTheDocument();
    expect(onChanged).not.toHaveBeenCalled();
  });

  it("shows the monthly table with estimated figures in text and paid flags with the difference", async () => {
    await renderSection();
    const rows = within(screen.getByRole("table", { name: "Child support months" })).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("Sep 2026");
    expect(rows[1]).toHaveTextContent("114.00 · Aug 2026");
    expect(rows[1]).toHaveTextContent("€ 251,10");
    expect(rows[1]).toHaveTextContent("differs by € 1,10");
    expect(rows[2]).toHaveTextContent("114.50 · Sep 2026");
    expect(rows[2]).toHaveTextContent("€ 0,00");
    expect(rows[2]).toHaveTextContent("unpaid");
    expect(rows[3]).toHaveTextContent("115.03 · Oct 2026 · estimated");
    expect(rows[3]).toHaveTextContent("€ 371,57");
    expect(rows[3].textContent).not.toMatch(/unpaid|differs/);  // a future month has nothing paid yet
  });

  it("shows loading, then the error with a way to try again", async () => {
    apiMock.mockImplementationOnce(() => new Promise(() => {}));  // stays loading
    render(<ChildSupportSection today={TODAY} onChanged={vi.fn()} onNotice={vi.fn()} />);
    expect(screen.getByLabelText("Loading child support")).toBeInTheDocument();
    cleanup();
    apiMock.mockImplementationOnce(() => Promise.reject(new Error("Unexpected response from /api/child-support.")));
    render(<ChildSupportSection today={TODAY} onChanged={vi.fn()} onNotice={vi.fn()} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Unexpected response from /api/child-support.");
    expect(screen.queryByLabelText("Child support this month")).not.toBeInTheDocument();
    apiMock.mockImplementation(async (url: string) =>
      url === "/api/recurring?account_type=personal" ? { items: recurringItems } : data);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByLabelText("Child support this month")).toBeInTheDocument();
  });

  it("shows the empty state, and Set first base opens the edit form to add a payee", async () => {
    data = { ...data, payees: [], bases: [] };
    const props = { onChanged: vi.fn(), onNotice: vi.fn() };
    render(<ChildSupportSection today={TODAY} {...props} />);
    expect(await screen.findByText(/No child support set up yet/)).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Child support months" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Set first base" }));
    fireEvent.change(screen.getByLabelText("Label of New payee"), { target: { value: "  Co-parent " } });
    fireEvent.change(screen.getByLabelText("Linked recurring payment of New payee"), { target: { value: "11" } });
    fireEvent.click(screen.getByRole("button", { name: "Add payee" }));
    await waitFor(() => expect(calls("POST")).toContainEqual(["/api/child-support/payees", {
      method: "POST", json: { label: "Co-parent", recurring_item_id: 11 },
    }]));
    expect(props.onNotice).toHaveBeenCalledWith("Added the payee.");
  });

  it("names a payee's own index month when it differs from the month's", async () => {
    data.months = [month({
      rows: [
        { payee_id: 1, amount: 25000, base_id: 5, indexed: null, extras: [], index_month: "2026-09", state: "ok", missing_month: null },
        { payee_id: 2, amount: 12000, base_id: 6, indexed: null, extras: [], index_month: "2026-06", state: "ok", missing_month: null },
      ],
    })];
    await renderSection();
    const cells = within(screen.getByRole("table", { name: "Child support months" })).getAllByRole("cell");
    expect(cells[2].textContent).not.toContain("index");
    expect(cells[3]).toHaveTextContent("index Jun 2026");
  });

  it("shows a month's extras, saves one month's number and adds an extra", async () => {
    data.extras = [{ id: 7, payee_id: 1, label: "Swimming", price: "10.00", default_count: 4, start_month: "2026-10", end_month: null }];
    data.months = [month({
      rows: [{ payee_id: 1, amount: 29000, base_id: 5, indexed: 25000, extras: [{ extra_id: 7, count: 4, own: false, amount: 4000 }], index_month: "2026-09", state: "ok", missing_month: null }],
    })];
    await renderSection();
    expect(screen.getByRole("table", { name: "Child support months" })).toHaveTextContent("€ 250,00 + € 40,00");
    const count = screen.getByLabelText("Swimming in Oct 2026");
    fireEvent.change(count, { target: { value: "x" } });
    fireEvent.blur(count);
    expect(calls("PUT")).toHaveLength(0);
    // Emptied while the default counts: the number in force comes back, and nothing is saved.
    fireEvent.change(count, { target: { value: "" } });
    fireEvent.blur(count);
    expect(count).toHaveValue("4");
    expect(calls("PUT")).toHaveLength(0);
    fireEvent.change(count, { target: { value: "5" } });
    fireEvent.blur(count);
    await waitFor(() => expect(calls("PUT")).toEqual([["/api/child-support/extras/7/counts/2026-10", { method: "PUT", json: { count: 5 } }]]));
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("New extra name"), { target: { value: "Judo" } });
    fireEvent.change(screen.getByLabelText("New extra price"), { target: { value: "12,50" } });
    fireEvent.change(screen.getByLabelText("New extra start month"), { target: { value: "2026-11" } });
    await waitFor(() => expect(screen.getByRole("button", { name: "Add extra" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Add extra" }));
    await waitFor(() => expect(calls("POST")).toContainEqual(["/api/child-support/extras", {
      method: "POST", json: { payee_id: 1, label: "Judo", price: "12,50", default_count: 4, start_month: "2026-11" },
    }]));
  });

  it("goes back to the default when a month's own number is emptied", async () => {
    data.extras = [{ id: 7, payee_id: 1, label: "Swimming", price: "10.00", default_count: 4, start_month: "2026-10", end_month: null }];
    data.months = [month({
      rows: [{ payee_id: 1, amount: 27000, base_id: 5, indexed: 25000, extras: [{ extra_id: 7, count: 2, own: true, amount: 2000 }], index_month: "2026-09", state: "ok", missing_month: null }],
    })];
    await renderSection();
    const count = screen.getByLabelText("Swimming in Oct 2026");
    fireEvent.change(count, { target: { value: "" } });
    fireEvent.blur(count);
    await waitFor(() => expect(calls("PUT")).toEqual([["/api/child-support/extras/7/counts/2026-10", { method: "PUT", json: { count: null } }]]));
  });

  it("sets a new base for every payee in one call, and explains what is missing", async () => {
    await renderSection();
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("button", { name: "Set new base" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Enter the start month of the new base.");
    expect(calls("POST")).toHaveLength(0);
    fireEvent.change(screen.getByLabelText("New base start month"), { target: { value: "2026-06" } });
    fireEvent.change(screen.getByLabelText("New base amount for Co-parent"), { target: { value: "260,00" } });
    fireEvent.change(screen.getByLabelText("New base amount for Common account"), { target: { value: "130,00" } });
    fireEvent.change(screen.getByLabelText("New base indexed"), { target: { value: "3" } });
    fireEvent.change(screen.getByLabelText("New base note"), { target: { value: "Raise" } });
    fireEvent.click(screen.getByRole("button", { name: "Set new base" }));
    await waitFor(() => expect(calls("POST")).toContainEqual(["/api/child-support/bases", {
      method: "POST",
      json: { start_month: "2026-06", index_every: 3, note: "Raise", amounts: { "1": "260,00", "2": "130,00" } },
    }]));
  });

  it("links a payee to another recurring payment and deletes a base", async () => {
    await renderSection();
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Linked recurring payment of Common account"), { target: { value: "11" } });
    fireEvent.click(screen.getByRole("button", { name: "Save payee Common account" }));
    await waitFor(() => expect(calls("PATCH")).toContainEqual(["/api/child-support/payees/2", {
      method: "PATCH", json: { label: "Common account", recurring_item_id: 11 },
    }]));
    vi.spyOn(window, "confirm").mockReturnValue(true);
    fireEvent.click(screen.getByRole("button", { name: "Delete base of Common account from 2026-01" }));
    await waitFor(() => expect(calls("DELETE")).toContainEqual([
      "/api/child-support/bases/6", { method: "DELETE" },
    ]));
  });

  it("updates the health index on click and reports what it added", async () => {
    const { onChanged } = await renderSection();
    fireEvent.click(screen.getByRole("button", { name: "Update health index" }));
    const note = await screen.findByRole("status");
    expect(note).toHaveTextContent("Added 2 months; latest is Oct 2026");
    expect(calls("POST")).toContainEqual(["/api/health-index/refresh", { method: "POST" }]);
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
  });

  it("shows the download failure next to the button and offers to type the figure in", async () => {
    await renderSection();
    apiMock.mockImplementationOnce(() => Promise.reject(
      new Error("Downloading the health index from Statbel failed (no network); type the figure in by hand instead."),
    ));
    fireEvent.click(screen.getByRole("button", { name: "Update health index" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Downloading the health index from Statbel failed");
    fireEvent.click(screen.getByRole("button", { name: "Type the figure in" }));
    fireEvent.change(screen.getByLabelText("Manual health index month"), { target: { value: "2026-10" } });
    fireEvent.change(screen.getByLabelText("Manual health index figure"), { target: { value: "115,03" } });
    fireEvent.click(screen.getByRole("button", { name: "Save health index" }));
    await waitFor(() => expect(calls("PUT")).toContainEqual([
      "/api/health-index/2026-10", { method: "PUT", json: { value: "115,03" } },
    ]));
  });
});
