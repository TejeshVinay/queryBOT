import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import GroupingWorkbench from "./GroupingWorkbench";

it("makes an agent proposal editable and saves a draft only when requested", async () => {
  const draft = {
    rule_key: "RULE-1", description: "Group by account", table: "alerts", record_id: "id",
    keys: ["account"], eligibility: [{ column: "score", equals: 4 }, { column: "closed_at", equals: null }],
    null_keys: "exclude" as const, minimum_size: 2,
  };
  const api = vi.fn(async (path: string, options?: RequestInit) => {
    if (path.endsWith("/grouping-permissions")) return { draft: true, review: true, approve: true, manage: true };
    if (options?.method === "POST") return { id: "rule", rule_key: "RULE-1", version: 1, status: "draft", validation: null };
    return [];
  });
  render(<GroupingWorkbench api={api} sources={[{ id: "source", alias: "Fixture", display_name: null }]}
    workbookRule={null} proposal={{ source_id: "source", draft }} onInvestigate={vi.fn()} />);
  const save = await screen.findByRole("button", { name: "Save rule draft" });
  expect(screen.getByLabelText("Grouping columns, separated by commas")).toHaveValue("account");
  expect(api.mock.calls.every(([, options]) => options?.method !== "POST")).toBe(true);
  fireEvent.click(save);
  await waitFor(() => expect(api.mock.calls.some(([, options]) => options?.method === "POST")).toBe(true));
  const submitted = api.mock.calls.find(([, options]) => options?.method === "POST");
  expect(submitted?.[0]).toBe("/sources/source/grouping-rules");
  expect(JSON.parse(String(submitted?.[1]?.body)).eligibility).toEqual(draft.eligibility);
});
