import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import ResultCard from "./ResultCard";

it("sorts and pages loaded rows without suggesting the storage limit is the total", () => {
  const rows = Array.from({ length: 12 }, (_, i) => [`Record ${12 - i}`, 12 - i]);
  render(<ResultCard artifact={{ id: "a", source_id: "s", sql: "select item, amount", columns: ["item", "amount"], rows, truncated: true, next_offset: 12, row_count: 100, total_matching_rows: null }}
    index={0} busy={false} loadMore={vi.fn()} download={vi.fn()} reference={vi.fn()} report={vi.fn()} remember={vi.fn()} />);
  expect(screen.getByText(/100 stored rows \/ total unknown/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "amount" }));
  expect(within(screen.getAllByRole("row")[1]).getByText("Record 1")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Next page" }));
  expect(screen.getByText("Record 12")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Filter loaded rows"), { target: { value: "Record 2" } });
  expect(screen.getAllByRole("row")).toHaveLength(2);
  expect(screen.queryByText("select item, amount")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "SQL" }));
  expect(screen.getByText("select item, amount")).toBeInTheDocument();
});
