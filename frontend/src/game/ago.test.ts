import { expect, it } from "vitest";
import { ago } from "./ago";

it("says how long ago a time was", () => {
  const now = Date.parse("2026-12-25T12:00:00Z");
  expect(ago("2026-12-25T11:59:30Z", now)).toBe("just now");
  expect(ago("2026-12-25T12:00:05Z", now)).toBe("just now"); // the server's clock is a little ahead
  expect(ago("2026-12-25T11:15:00Z", now)).toBe("45 minutes ago");
  expect(ago("2026-12-25T10:00:00Z", now)).toBe("2 hours ago");
  expect(ago("2026-12-24T10:00:00Z", now)).toBe("yesterday");
  expect(ago("2026-12-13T10:00:00Z", now)).toBe("12 days ago");
});
