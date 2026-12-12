import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "./App";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("App shell", () => {
  it("renders the product name", () => {
    render(<App />);
    expect(screen.getByRole("heading", { name: "QueryBOT" })).toBeInTheDocument();
  });

  it("states that the backend is not connected", () => {
    render(<App />);
    expect(screen.getByRole("status")).toHaveTextContent(/backend not connected/i);
  });

  it("performs no API call", () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    render(<App />);
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});
