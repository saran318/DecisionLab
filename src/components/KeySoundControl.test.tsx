import { afterEach, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { KeySoundControl } from "./KeySoundControl";

afterEach(() => vi.unstubAllGlobals());

it("starts unmuted on every load, stops when muted, and resumes when unmuted", async () => {
  const user = userEvent.setup();
  const start = vi.fn();
  const close = vi.fn(async () => {});
  const createBuffer = vi.fn(() => ({ getChannelData: () => new Float32Array(3000) }));
  vi.stubGlobal("AudioContext", class {
    sampleRate = 44100;
    createBuffer = createBuffer;
    createBufferSource = () => ({ connect: vi.fn(), start });
    close = close;
  });
  const controls = <><KeySoundControl /><button>Example key</button></>;
  const view = render(controls);
  const toggle = () => screen.getByRole("button", { name: "Key sounds" });
  const press = () => user.click(screen.getByText("Example key"));
  expect(toggle()).toHaveAttribute("aria-pressed", "true");
  await press();
  expect(createBuffer).toHaveBeenCalledTimes(1);
  expect(start).toHaveBeenCalledTimes(1);
  await user.click(toggle());
  expect(toggle()).toHaveAttribute("aria-pressed", "false");
  expect(close).toHaveBeenCalledTimes(1);
  await press();
  expect(start).toHaveBeenCalledTimes(1);
  await user.click(toggle());
  expect(toggle()).toHaveAttribute("aria-pressed", "true");
  expect(start).toHaveBeenCalledTimes(2);
  view.unmount();
  expect(close).toHaveBeenCalledTimes(2);
  // Fresh mount always starts unmuted again.
  render(controls);
  expect(toggle()).toHaveAttribute("aria-pressed", "true");
});
