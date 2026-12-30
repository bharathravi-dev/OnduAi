import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import { call, session } from "../api/client";
import type { Role } from "../api/types";
import { Problem } from "../components/ui";

const ROLES: [Role, string, string][] = [
  ["SALES", "Sales", "Create campaigns, start runs and review opportunities"],
  ["ADMIN", "Admin", "Everything Sales can do, plus documents, services and settings"],
  ["VIEWER", "Viewer", "Read campaigns, leads and opportunities"],
];

export function SignIn() {
  const client = useQueryClient();
  useEffect(() => {
    document.title = "Sign in · OnduAI";
  }, []);
  const signIn = useMutation({
    mutationFn: (role: Role) => call<{ accessToken: string }>("/auth/demo", { method: "POST", json: { role } }),
    onSuccess: ({ accessToken }) => {
      client.clear();
      session.set(accessToken);
    },
  });
  return (
    <main className="sign-in">
      <img src="/icon.svg" alt="" width="44" height="44" />
      <h1>OnduAI</h1>
      <p className="intro">Finds companies that may need our services and shows the evidence for each one.</p>
      <h2>Choose a demo role</h2>
      <ul>
        {ROLES.map(([role, name, does]) => (
          <li key={role}>
            <button type="button" disabled={signIn.isPending} onClick={() => signIn.mutate(role)}>
              <strong>{name}</strong>
              <span>{does}</span>
            </button>
          </li>
        ))}
      </ul>
      {signIn.isError && <Problem error={signIn.error} />}
      <p className="small">This demo uses sample data. No password is needed.</p>
    </main>
  );
}
