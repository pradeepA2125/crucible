import { expect, it } from "vitest";
import { stopIn } from "../src/voice/stop-words.js";

it.each(["Stop.", "stop it", "No!", "No, no, no.", "Wait.", "Wait a second, please.", "Cancel that.", "Don't send it.", "Don’t send that message.", "Do not send it",
  "Hold on.", "Oh no, stop!", "Never mind.", "Please stop.", "Crucible, stop.", "Not yet."])("%s only stops", words => { expect(stopIn(words)).toBe("only"); });

it.each(["No, to Dana.", "Stop, make it 3:15.", "Wait, add that I'll bring lunch.", "Don't send it to Tom, send it to Anna."])(
  "%s stops and asks for more", words => { expect(stopIn(words)).toBe("and_more"); });

it.each(["Yes.", "Send it.", "Nothing else.", "Now open Slack.", "Okay.", "Notes, please.", "Tell Anna I can't wait.", "Open the bus stop page.", "", "…"])(
  "%s stops nothing", words => { expect(stopIn(words)).toBe("none"); });
