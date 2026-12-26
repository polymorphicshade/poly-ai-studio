import { expect, test } from "vitest"
import { chatName, mood, type Part } from "./api"

const part = (more: Partial<Part>): Part => ({ text: "Hm.", emotion: "neutral", intensity: "moderate", delivery: "normal", pace: "normal", direction: "", pause: 0, undertone: "neutral", undertone_intensity: "slight", ...more })

test("the mood of a message", () => {
  expect(mood([part({})])).toBeNull()
  expect(mood([part({ delivery: "whisper" })])).toBe("😐 Whisper")
  expect(mood([part({ emotion: "excitement", intensity: "strong" }), part({ emotion: "excitement", intensity: "strong" }), part({ emotion: "calm" })])).toBe("🤩 Very excited → 😌 Calm")
})

test("the temperament shows in it", () => {
  expect(mood([part({ emotion: "excitement", undertone: "sarcasm" })])).toBe("🤩 Excited, a little sarcastic")
  expect(mood([part({ emotion: "joy", undertone: "sarcasm", undertone_intensity: "strong", delivery: "loud" })])).toBe("😊 Happy, also very sarcastic, loud")
  expect(mood([part({ undertone: "sarcasm" })])).toBe("🙄 A little sarcastic")
})

test("a chat without a name", () => {
  expect(chatName({ title: "At sea", created: 0 })).toBe("At sea")
  expect(chatName({ title: "", created: 1e9 })).toContain("Chat of")
})
