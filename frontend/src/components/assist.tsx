import { useRef } from "react";
import { useNavigate } from "react-router";

import { call, newKey } from "../api/client";
import { useChange } from "../api/hooks";
import type { RunAccepted } from "../api/types";

/** Asks an agent for something, then opens its run. The same question keeps its key, so a second press starts nothing new. */
export function useAsk(path: string) {
  const navigate = useNavigate();
  const sent = useRef({ body: "", key: "" });
  return useChange(
    (json: object) => {
      const body = JSON.stringify(json);
      if (sent.current.body !== body) sent.current = { body, key: newKey() };
      return call<RunAccepted>(path, { method: "POST", json, key: sent.current.key });
    },
    (run) => {
      sent.current = { body: "", key: "" };
      void navigate(`/executions/${run.executionId}`);
    },
  );
}

export type Extra = "AG-007" | "AG-010";
const EXTRAS: [Extra, string][] = [
  ["AG-007", "Who may decide: roles and public professional pages"],
  ["AG-010", "Which vendors the company already uses"],
];

export function Extras({ value, onChange }: { value: Extra[]; onChange: (value: Extra[]) => void }) {
  return (
    <fieldset>
      <legend>Also look for (optional)</legend>
      {EXTRAS.map(([code, text]) => (
        <label key={code} className="check">
          <input
            type="checkbox"
            checked={value.includes(code)}
            onChange={(e) => onChange(e.target.checked ? [...value, code] : value.filter((x) => x !== code))}
          />
          {text}
        </label>
      ))}
    </fieldset>
  );
}
