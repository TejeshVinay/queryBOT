import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App";

afterEach(() => { vi.unstubAllGlobals(); });

describe("QueryBOT investigation", () => {
  it("opens the local demo workspace without displaying a login form", async () => {
    const fetchSpy = vi.fn().mockResolvedValue({ ok: true, json: async () => [] });
    vi.stubGlobal("fetch", fetchSpy);
    render(<App localDemo />);
    expect(screen.queryByLabelText("Access token")).not.toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "What would you like to investigate?" })).toBeInTheDocument();
    expect(fetchSpy.mock.calls[0][1].headers.get("Authorization")).toBe("Bearer fixture:fixture:demo");
    expect(fetchSpy.mock.calls[0][1].headers.has("X-Workspace-Id")).toBe(false);
  });

  it("lets the local demo retry if the backend is not running yet", async () => {
    const fetchSpy = vi.fn().mockRejectedValueOnce(new Error("unavailable"))
      .mockResolvedValue({ ok: true, json: async () => [] });
    vi.stubGlobal("fetch", fetchSpy);
    render(<App localDemo />);
    fireEvent.click(await screen.findByRole("button", { name: "Retry connection" }));
    expect(await screen.findByRole("heading", { name: "What would you like to investigate?" })).toBeInTheDocument();
  });

  it("does not send a request before the user connects", () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    render(<App />);
    expect(screen.getByRole("heading", { name: "QueryBOT" })).toBeInTheDocument();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("connects and sends a question through a private conversation", async () => {
    const fetchSpy = vi.fn()
      .mockResolvedValueOnce({ ok: true, json: async () => [{ id: "1", alias: "DB", display_name: null, kind: "sqlite" }] })
      .mockResolvedValueOnce({ ok: true, json: async () => [] })
      .mockResolvedValueOnce({ ok: true, json: async () => ({ id: "conversation" }) })
      .mockResolvedValueOnce(new Response(new ReadableStream({
        start(controller) {
          const encoder = new TextEncoder();
          controller.enqueue(encoder.encode('data: {"type":"tool_started","name":"search_schema"}\n\ndata: {"type":'));
          controller.enqueue(encoder.encode('"complete","result":{"content":"The database has artists.","events":[]}}\n\n'));
          controller.close();
        },
      })));
    vi.stubGlobal("fetch", fetchSpy);
    render(<App />);
    fireEvent.change(screen.getByLabelText("Access token"), { target: { value: "fixture:fixture:alice" } });
    fireEvent.change(screen.getByLabelText("Workspace ID"), { target: { value: "workspace" } });
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));
    expect(await screen.findByRole("heading", { name: "What would you like to investigate?" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Analysis mode"), { target: { value: "deep" } });
    fireEvent.change(screen.getByLabelText("Question"), { target: { value: "What tables?" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText(/The database has artists/)).toBeInTheDocument();
    expect(screen.getByRole("complementary", { name: "Investigation details" })).toHaveTextContent("Search database metadata");
    expect(fetchSpy).toHaveBeenCalledTimes(4);
    expect(fetchSpy.mock.calls[3][0]).toBe("/api/conversations/conversation/turns/stream");
    expect(JSON.parse(fetchSpy.mock.calls[3][1].body).effort).toBe("deep");
    expect(fetchSpy.mock.calls[0][1].headers.get("X-Workspace-Id")).toBe("workspace");
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    fireEvent.click(screen.getByRole("button", { name: "Disconnect" }));
    await waitFor(() => expect(screen.getByLabelText("Access token")).toHaveValue(""));
  });

  it("shows a sanitized connection error", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, json: async () => ({ error: { message: "invalid credentials" } }) }));
    render(<App />);
    fireEvent.change(screen.getByLabelText("Access token"), { target: { value: "invalid" } });
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));
    expect(await screen.findByRole("status")).toHaveTextContent("invalid credentials");
  });

  it("waits for the server run ID before cancelling an investigation", async () => {
    let stream!: (response: Response) => void;
    const fetchSpy = vi.fn().mockResolvedValueOnce({ ok: true, json: async () => [] })
      .mockResolvedValueOnce({ ok: true, json: async () => [] })
      .mockResolvedValueOnce({ ok: true, json: async () => ({ id: "conversation" }) })
      .mockImplementationOnce(() => new Promise<Response>(resolve => { stream = resolve; }))
      .mockResolvedValueOnce({ ok: true, json: async () => ({ status: "cancelled" }) })
      .mockResolvedValueOnce({ ok: true, json: async () => ({ retry_run_id: "run" }) });
    vi.stubGlobal("fetch", fetchSpy);
    render(<App />);
    fireEvent.change(screen.getByLabelText("Access token"), { target: { value: "test" } });
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));
    fireEvent.change(await screen.findByLabelText("Question"), { target: { value: "Count alerts" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(stream).toBeTypeOf("function"));
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    stream(new Response(new ReadableStream({ start() {} }), { headers: { "X-Run-Id": "run" } }));
    await screen.findByRole("button", { name: "Retry interrupted investigation" });
    expect(fetchSpy.mock.calls[4][0]).toBe("/api/investigations/run/cancel");
  });
});
