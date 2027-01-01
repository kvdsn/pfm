import { useCallback, useEffect, useState } from "react";
import type { ChildSupport, ChildSupportBase, ChildSupportMonth, ChildSupportPayee, RecurringItem } from "./types";
import { api, errorMessage } from "./api";
import { money } from "./format";

const monthLabel = (key: string) =>
  new Date(`${key}-01T00:00:00Z`).toLocaleDateString(undefined, { month: "short", year: "numeric", timeZone: "UTC" });
const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? "" : "s"}`;
/** An index figure without the euro sign, with Statbel's two decimals. */
const figure = (value: number) => value.toFixed(2);
/** The confirmed Personal recurring payments a payee can be linked to. */
const confirmedItems = (items: RecurringItem[]) => items.filter((item): item is RecurringItem & { id: number } => item.id !== null && item.status === "confirmed");

/** How often a base can be indexed, in months. */
const INTERVALS: Record<number, string> = { 1: "Every month", 3: "Every 3 months", 6: "Every 6 months", 12: "Every 12 months" };

type BaseDraft = { start: string; reference: string; every: number; note: string; amounts: Record<number, string> };
const emptyBase: BaseDraft = { start: "", reference: "", every: 1, note: "", amounts: {} };

/** What one payee's cell of the monthly table says, and which month's figure is missing. */
function amountText(row: ChildSupportMonth["rows"][number]): string {
  if (row.state === "ok") return money((row.amount ?? 0) / 100);
  if (row.state === "index_missing" || row.state === "reference_missing") return `No figure for ${row.missing_month}`;
  return "—";
}

/** A payee row of the edit form: its label and the Personal recurring payment it is linked to. */
function PayeeRow({
  payee, items, busy, onSave, onDelete,
}: {
  /** Null for the row that adds a payee. */
  payee: ChildSupportPayee | null;
  items: RecurringItem[];
  busy: boolean;
  onSave: (label: string, recurringItemId: number | null) => void;
  onDelete?: () => void;
}) {
  const saved = {
    label: payee?.label ?? "",
    link: payee?.recurring_item_id == null ? "" : String(payee.recurring_item_id),
  };
  const [label, setLabel] = useState(saved.label);
  const [link, setLink] = useState(saved.link);
  const changed = payee !== null && (label.trim() !== saved.label || link !== saved.link);
  const name = payee?.label ?? "New payee";
  const choices = confirmedItems(items);
  return (
    <div className="plan-buffer-row">
      <label>Label
        <input
          type="text"
          aria-label={`Label of ${name}`}
          value={label}
          onChange={(event) => setLabel(event.target.value)}
        />
      </label>
      <label>Linked recurring payment
        <select
          aria-label={`Linked recurring payment of ${name}`}
          value={link}
          onChange={(event) => setLink(event.target.value)}
        >
          <option value="">Not linked</option>
          {choices.map((item) => (
            <option key={item.id} value={item.id}>{item.merchant} · {money(item.amount)}</option>
          ))}
        </select>
      </label>
      <button
        type="button"
        className="btn sm"
        aria-label={payee ? `Save payee ${payee.label}` : "Add payee"}
        disabled={busy || (payee !== null && !changed)}
        onClick={() => onSave(label.trim(), link === "" ? null : Number(link))}
      >{payee ? "Save payee" : "Add payee"}</button>
      {payee && onDelete && (
        <button
          type="button"
          className="btn sm"
          aria-label={`Delete payee ${payee.label}`}
          disabled={busy}
          onClick={onDelete}
        >Delete payee</button>
      )}
    </div>
  );
}

/** The child support section: payees, bases and the monthly amounts indexed to the health index. */
export function ChildSupportSection({
  today, onChanged, onNotice,
}: {
  /** The forecast's today, as an ISO date; names the month the summary shows. */
  today: string;
  onChanged: () => void;
  onNotice: (message: string) => void;
}) {
  const [data, setData] = useState<ChildSupport | null>(null);
  const [items, setItems] = useState<RecurringItem[]>([]);
  const [loadError, setLoadError] = useState("");
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [refreshNote, setRefreshNote] = useState("");
  const [refreshError, setRefreshError] = useState("");
  const [newBase, setNewBase] = useState<BaseDraft>(emptyBase);
  const [manual, setManual] = useState({ month: "", value: "" });

  const load = useCallback(async () => {
    setLoadError("");
    try {
      const [next, recurring] = await Promise.all([
        api<ChildSupport>("/api/child-support"),
        api<{ items: RecurringItem[] }>("/api/recurring?account_type=personal"),
      ]);
      setData(Array.isArray(next?.months) ? next : null);
      setItems(Array.isArray(recurring?.items) ? recurring.items : []);
    } catch (cause) {
      setData(null);
      setLoadError(errorMessage(cause, "Could not load the child support"));
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  /** Runs one change, reloads the section and tells App to reload the forecast. */
  const run = async (action: () => Promise<void>, failure: string) => {
    setBusy(true);
    setError("");
    try {
      await action();
      await load();
      onChanged();
    } catch (cause) {
      setError(errorMessage(cause, failure));
    } finally {
      setBusy(false);
    }
  };

  const savePayee = (payee: ChildSupportPayee | null, label: string, recurringItemId: number | null) => {
    if (label === "") return setError("Enter a label for the payee.");
    void run(async () => {
      if (payee === null) {
        await api<ChildSupportPayee>("/api/child-support/payees", {
          method: "POST", json: { label, recurring_item_id: recurringItemId },
        });
        onNotice("Added the payee.");
      } else {
        await api<ChildSupportPayee>(`/api/child-support/payees/${payee.id}`, {
          method: "PATCH", json: { label, recurring_item_id: recurringItemId },
        });
        onNotice("Saved the payee.");
      }
    }, "Could not save the payee");
  };
  const deletePayee = (payee: ChildSupportPayee) => {
    if (!window.confirm(`Delete payee “${payee.label}” and all its bases? Its amounts leave the forecast.`)) return;
    return run(async () => {
      await api(`/api/child-support/payees/${payee.id}`, { method: "DELETE" });
      onNotice("Removed the payee, and its bases with it.");
    }, "Could not remove the payee");
  };

  const setBase = () => {
    if (newBase.start.trim() === "") return setError("Enter the start month of the new base.");
    const amounts: Record<string, string> = {};
    for (const payee of data?.payees ?? []) {
      const text = (newBase.amounts[payee.id] ?? "").trim();
      if (text !== "") amounts[String(payee.id)] = text;
    }
    if (Object.keys(amounts).length === 0) return setError("Enter an amount for at least one payee.");
    void run(async () => {
      await api<ChildSupportBase[]>("/api/child-support/bases", {
        method: "POST",
        json: {
          start_month: newBase.start.trim(),
          ...(newBase.reference.trim() !== "" ? { reference_month: newBase.reference.trim() } : {}),
          index_every: newBase.every,
          note: newBase.note.trim(),
          amounts,
        },
      });
      setNewBase(emptyBase);
      onNotice("Set the new base.");
    }, "Could not set the base");
  };
  const deleteBase = (base: ChildSupportBase) => {
    if (!window.confirm(`Delete the base of ${base.label} from ${base.start_month}?`)) return;
    return run(async () => {
      await api(`/api/child-support/bases/${base.id}`, { method: "DELETE" });
      onNotice("Removed the base.");
    }, "Could not remove the base");
  };

  const updateIndex = async () => {
    setBusy(true);
    setRefreshNote("");
    setRefreshError("");
    try {
      const result = await api<{ added: number; changed: number; latest_month: string }>(
        "/api/health-index/refresh", { method: "POST" },
      );
      await load();
      onChanged();
      const latest = `latest is ${monthLabel(result.latest_month)}`;
      setRefreshNote(result.added > 0
        ? `Added ${plural(result.added, "month")}; ${latest}`
        : result.changed > 0
          ? `Changed ${plural(result.changed, "figure")}; ${latest}`
          : `Already up to date; ${latest}`);
    } catch (cause) {
      setRefreshError(errorMessage(cause, "Could not update the health index"));
    } finally {
      setBusy(false);
    }
  };

  const saveIndex = () => {
    if (manual.month.trim() === "" || manual.value.trim() === "") return setError("Enter a month and its figure.");
    void run(async () => {
      await api(`/api/health-index/${manual.month.trim()}`, { method: "PUT", json: { value: manual.value.trim() } });
      setManual({ month: "", value: "" });
      onNotice(`Saved the health index for ${monthLabel(manual.month.trim())}.`);
    }, "Could not save the health index");
  };

  const payees = data?.payees ?? [];
  const bases = data?.bases ?? [];
  const setUp = payees.length > 0 && bases.length > 0;
  const currentMonth = today.slice(0, 7);
  const summaryRow = data?.months.find((month) => month.month === currentMonth)
    ?? data?.months.find((month) => month.total !== null)
    ?? data?.months[0];
  const unlinked = payees.some((payee) => payee.recurring_item_id === null);

  const summaryParts = payees.map((payee) => {
    const row = summaryRow?.rows.find((entry) => entry.payee_id === payee.id);
    return `${payee.label} ${row ? amountText(row) : "—"}`;
  });
  const indexButtons = (
    <>
      <button type="button" className="btn sm" disabled={busy} onClick={() => void updateIndex()}>
        Update health index
      </button>
      {refreshNote && <span role="status" className="muted small">{refreshNote}</span>}
      {refreshError && (
        <span className="plan-index-failure">
          <span className="recurring-error" role="alert">{refreshError}</span>
          {!editing && (
            <button type="button" className="btn sm" onClick={() => { setError(""); setEditing(true); }}>
              Type the figure in
            </button>
          )}
        </span>
      )}
    </>
  );

  return (
    <section className="panel plan-panel" aria-label="Child support">
      <div className="plan-heading-row">
        <h4 className="plan-heading">Child support</h4>
        {data && !editing && (
          <button type="button" className="btn sm" onClick={() => { setError(""); setEditing(true); }}>
            Edit
          </button>
        )}
      </div>
      <p className="muted small">
        What you pay each payee every month, indexed to the Belgian health index. The amounts feed the forecast
        through each payee's linked recurring payment.
      </p>

      {loadError ? (
        <>
          <p className="recurring-error" role="alert">{loadError}</p>
          <div className="plan-actions">
            <button type="button" className="btn" onClick={() => void load()}>Try again</button>
          </div>
        </>
      ) : !data ? (
        <p className="muted small" aria-label="Loading child support">Loading the child support…</p>
      ) : editing ? (
        <div className="recurring-form plan-form child-support-form" aria-label="Edit child support">
          <h5 className="plan-subheading">Payees</h5>
          <p className="muted small">Paid from Personal. Only a linked recurring payment feeds the forecast.</p>
          {payees.map((payee) => (
            <PayeeRow
              key={`${payee.id}\u0000${payee.label}\u0000${payee.recurring_item_id}`}
              payee={payee}
              items={items}
              busy={busy}
              onSave={(label, recurringItemId) => savePayee(payee, label, recurringItemId)}
              onDelete={() => void deletePayee(payee)}
            />
          ))}
          <PayeeRow payee={null} items={items} busy={busy} onSave={(label, recurringItemId) => savePayee(null, label, recurringItemId)} />

          <h5 className="plan-subheading">Bases</h5>
          {bases.length > 0 ? (
            <div className="table-scroll">
              <table className="rules-table plan-table" aria-label="Child support bases">
                <thead>
                  <tr><th>Payee</th><th>Start month</th><th className="numeric">Amount</th><th>Reference month</th><th>Indexed</th><th>Note</th><th /></tr>
                </thead>
                <tbody>
                  {bases.map((base) => (
                    <tr key={base.id}>
                      <td>{base.label}</td>
                      <td className="nowrap">{base.start_month}</td>
                      <td className="numeric nowrap">{money(base.amount)}</td>
                      <td className="nowrap">{base.reference_month}</td>
                      <td className="nowrap">{INTERVALS[base.index_every]}</td>
                      <td className="truncate-cell" title={base.note}>{base.note || "—"}</td>
                      <td className="rules-actions">
                        <button
                          type="button"
                          className="btn sm"
                          aria-label={`Delete base of ${base.label} from ${base.start_month}`}
                          disabled={busy}
                          onClick={() => void deleteBase(base)}
                        >Delete base</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <p className="muted small">No base set yet; the first one starts the payments.</p>}
          <div className="plan-buffer">
            <div className="plan-buffer-row">
              <label>Start month
                <input
                  type="text" inputMode="numeric" placeholder="YYYY-MM"
                  aria-label="New base start month"
                  value={newBase.start}
                  onChange={(event) => setNewBase({ ...newBase, start: event.target.value })}
                />
              </label>
              {payees.map((payee) => (
                <label key={payee.id}>Amount for {payee.label}
                  <input
                    type="text" inputMode="decimal" placeholder="Per month"
                    aria-label={`New base amount for ${payee.label}`}
                    value={newBase.amounts[payee.id] ?? ""}
                    onChange={(event) => setNewBase({
                      ...newBase, amounts: { ...newBase.amounts, [payee.id]: event.target.value },
                    })}
                  />
                </label>
              ))}
              <label>Reference month
                <input
                  type="text" inputMode="numeric" placeholder="YYYY-MM"
                  aria-label="New base reference month"
                  value={newBase.reference}
                  onChange={(event) => setNewBase({ ...newBase, reference: event.target.value })}
                />
                <span className="muted">Empty: the month before the start month</span>
              </label>
              <label>Indexed
                <select
                  aria-label="New base indexed"
                  value={newBase.every}
                  onChange={(event) => setNewBase({ ...newBase, every: Number(event.target.value) })}
                >
                  {Object.entries(INTERVALS).map(([months, label]) => <option key={months} value={months}>{label}</option>)}
                </select>
                <span className="muted">Counted from the start month</span>
              </label>
              <label>Note
                <input
                  type="text" placeholder="Why the new base"
                  aria-label="New base note"
                  value={newBase.note}
                  onChange={(event) => setNewBase({ ...newBase, note: event.target.value })}
                />
              </label>
              <button type="button" className="btn sm" disabled={busy} onClick={setBase}>Set new base</button>
            </div>
          </div>

          <h5 className="plan-subheading">Health index</h5>
          <p className="muted small">
            Update downloads Statbel's figures; nothing of yours is sent. Type a month's figure in by hand when the
            download fails or a figure is missing.
          </p>
          <div className="plan-buffer-row">
            {indexButtons}
            <label>Month
              <input
                type="text" inputMode="numeric" placeholder="YYYY-MM"
                aria-label="Manual health index month"
                value={manual.month}
                onChange={(event) => setManual({ ...manual, month: event.target.value })}
              />
            </label>
            <label>Figure
              <input
                type="text" inputMode="decimal" placeholder="Health index"
                aria-label="Manual health index figure"
                value={manual.value}
                onChange={(event) => setManual({ ...manual, value: event.target.value })}
              />
            </label>
            <button type="button" className="btn sm" disabled={busy} onClick={saveIndex}>Save health index</button>
          </div>

          {error && <p className="recurring-error" role="alert">{error}</p>}
          <div className="plan-actions">
            <button type="button" className="btn primary" onClick={() => setEditing(false)}>Done</button>
          </div>
        </div>
      ) : !setUp ? (
        <>
          <p className="muted small">{payees.length ? "No base set yet." : "No child support set up yet."}</p>
          <div className="plan-actions">
            <button type="button" className="btn" onClick={() => { setError(""); setEditing(true); }}>
              Set first base
            </button>
          </div>
        </>
      ) : (
        <div className="plan-settings-summary">
          <p className="plan-line" aria-label="Child support this month">
            {summaryRow ? `${monthLabel(summaryRow.month)}: ` : ""}
            {summaryParts.join(" · ")}
            {summaryRow?.total != null && <> · <strong>Total {money(summaryRow.total / 100)}</strong></>}
          </p>
          <p className="plan-line" aria-label="Child support health index">
            <span className="muted">Health index: </span>
            {data.latest_index_month
              ? `${monthLabel(data.latest_index_month)} ${figure(data.latest_index_value ?? 0)}`
              : "No health index figures yet"}
            {" · "}
            {indexButtons}
          </p>
        </div>
      )}

      {data && !editing && unlinked && (
        <p className="muted small">Payees without a linked recurring payment show here but don't change the forecast.</p>
      )}
      {data && bases.length > 0 && data.months.length > 0 && !editing && (
        <div className="table-scroll">
          <table className="rules-table plan-table" aria-label="Child support months">
            <thead>
              <tr>
                <th>Month</th>
                <th>Health index</th>
                {payees.map((payee) => <th key={payee.id} className="numeric">{payee.label}</th>)}
                <th className="numeric">Total</th>
                <th>Paid</th>
              </tr>
            </thead>
            <tbody>
              {data.months.map((month) => (
                <tr key={month.month}>
                  <td className="nowrap">{monthLabel(month.month)}</td>
                  <td className="nowrap">
                    {month.index === null ? "—" : figure(month.index)}
                    <span className="muted"> · {monthLabel(month.index_month)}</span>
                    {month.estimated && <> · <span>estimated</span></>}
                  </td>
                  {payees.map((payee) => {
                    const row = month.rows.find((entry) => entry.payee_id === payee.id);
                    return (
                      <td key={payee.id} className="numeric nowrap">
                        {row ? amountText(row) : "—"}
                        {row?.index_month && row.index_month !== month.index_month && (
                          <span className="muted"> · index {monthLabel(row.index_month)}</span>
                        )}
                      </td>
                    );
                  })}
                  <td className="numeric nowrap">{month.total === null ? "—" : money(month.total / 100)}</td>
                  <td className="nowrap">
                    {month.actual ? month.actual.map((actual) => {
                      const payee = payees.find((entry) => entry.id === actual.payee_id);
                      return (
                        <div key={actual.payee_id}>
                          {payees.length > 1 ? `${payee?.label}: ` : ""}{money(actual.actual)}
                          {actual.flag === "unpaid" && (
                            <span className="badge bad" title={`Expected ${money(actual.expected)}`}>unpaid</span>
                          )}
                          {actual.flag === "differs" && (
                            <span className="badge warn" title={`Expected ${money(actual.expected)}`}>
                              differs by {money(actual.difference)}
                            </span>
                          )}
                        </div>
                      );
                    }) : "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
