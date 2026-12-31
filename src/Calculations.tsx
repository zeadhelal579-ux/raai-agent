// Runs explicit calculations only on accepted cell or CSV evidence.
import { useState } from "react";
import type { FormEvent } from "react";
import { errorText, request } from "./api";
import { useText } from "./locale";

interface Calculation {
  value: string; unit: string; scope: string; input_count: number;
  inputs: { evidence_id: string; source_name: string; locator: string }[];
}

export default function Calculations({ onEvidence }: { onEvidence: (id: string) => void }) {
  const t = useText();
  const [operation, setOperation] = useState("sum");
  const [identifiers, setIdentifiers] = useState("");
  const [unit, setUnit] = useState("");
  const [scope, setScope] = useState("");
  const [column, setColumn] = useState("");
  const [result, setResult] = useState<Calculation>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const compute = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true); setError(""); setResult(undefined);
    try {
      setResult(await request<Calculation>("/knowledge/calculations", "POST", {
        operation, evidence_ids: identifiers.split(/[\s,]+/).filter(Boolean), unit, scope,
        record_field: column.trim() || undefined,
      }));
    } catch (problem) { setError(errorText(problem)); }
    finally { setBusy(false); }
  };
  return <details className="card">
    <summary>{t("Calculate from evidence", "احسب من الأدلة")}</summary>
    <form className="stack" onSubmit={compute}>
      <div className="field-grid">
        <label>{t("Operation", "العملية")}<select value={operation} onChange={event => setOperation(event.target.value)}>
          <option value="sum">{t("Sum", "المجموع")}</option>
          <option value="count_distinct">{t("Count distinct", "عدد القيم الفريدة")}</option>
          <option value="ratio">{t("Ratio", "النسبة")}</option>
        </select></label>
        <label>{t("Unit", "الوحدة")}<input required maxLength={80} value={unit} onChange={event => setUnit(event.target.value)} /></label>
        <label>{t("Scope", "النطاق")}<input required maxLength={200} value={scope} onChange={event => setScope(event.target.value)} /></label>
        <label>{t("CSV column name (for CSV rows)", "اسم عمود CSV عند اختيار صفوف CSV")}
          <input maxLength={200} value={column} onChange={event => setColumn(event.target.value)} /></label>
      </div>
      <label>{operation === "ratio" ? t("Evidence IDs, numerator then denominator", "معرّفات الأدلة، البسط ثم المقام") :
        t("Evidence IDs from cells or CSV rows", "معرّفات أدلة الخلايا أو صفوف CSV")}
        <textarea dir="ltr" rows={3} required value={identifiers} onChange={event => setIdentifiers(event.target.value)} />
      </label>
      <button className="button primary" disabled={busy}>{t("Calculate", "احسب")}</button>
    </form>
    {error && <p className="alert" role="alert">{error}</p>}
    {result && <div className="stack">
      <p role="status"><bdi><strong>{result.value} {result.unit}</strong> · {result.scope} · {result.input_count}</bdi></p>
      <ul className="compact-list">{result.inputs.map(item => <li key={item.evidence_id}>
        <button type="button" className="text-button" onClick={() => onEvidence(item.evidence_id)} dir="auto">
          {item.source_name} · {item.locator}</button></li>)}</ul>
    </div>}
  </details>;
}

