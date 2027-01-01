import { expect, test } from "vitest"
import { type Chat, chatName, EMPTY_SCENE, findRooms, mood, names, narration, newActions, type Part, roomLabels, roomsOf, toolText, unusedPlaces } from "./api"
import { readSaved } from "./saved"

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

test("what a tool was used for", () => {
  const text = (name: string, given: unknown, now = false) => toolText({ name, arguments: JSON.stringify(given) }, now)
  expect(text("web_search", { query: "tea" })).toEqual({ text: "Searched the web for “tea”" })
  expect(text("web_search", { query: "tea" }, true).text).toBe("Searching the web for “tea”")
  expect(text("read_page", { url: "https://www.tea.example/green/" })).toEqual({ text: "Read tea.example/green", url: "https://www.tea.example/green/" })
  expect(text("read_page", { url: "javascript:alert(1)" }).url).toBeUndefined()
  expect(text("send_mail", {}).text).toBe("Used send mail")
  expect(text("notebook_read", { page: "Plan" }, true).text).toBe("Reading “Plan” in your notebook")
  expect(text("notebook_search", {}).text).toBe("Looked in your notebook")
  expect(text("studio_do", { method: "POST", path: "/api/draw/drawings" }).text).toBe("Used AI Studio: POST /api/draw/drawings")
  expect(toolText({ name: "calculate", arguments: "{" }).text).toBe("Calculated ")
  expect(toolText({ name: "read_page", arguments: "null" }).text).toBe("Read a page")
})

test("a chat without a name", () => {
  expect(chatName({ title: "At sea", created: 0 })).toBe("At sea")
  expect(chatName({ title: "", created: 1e9 })).toContain("Chat of")
})

test("actions show where they change", () => {
  const did = (character_id: string | null, action: string) => ({ role: character_id ? ("character" as const) : ("user" as const), character_id, action })
  // The narrator does nothing, which changes nothing.
  expect(newActions([did(null, "sitting"), { role: "narrator", character_id: null, action: "" }, { role: "director", character_id: null, action: "" }, did(null, "sitting")])).toEqual(["sitting", "", "", ""])
  expect(newActions([did(null, "standing"), did("m", ""), did(null, "standing"), did("m", "standing"), did(null, ""), did(null, "standing")])).toEqual(["standing", "", "", "standing", "", "standing"])
})

test("a list of names", () => {
  expect([["Mara"], ["Mara", "Teo"], ["Mara", "Teo", "Ann"]].map((all) => names(all.map((name) => ({ name }))))).toEqual(["Mara", "Mara and Teo", "Mara, Teo and Ann"])
})

test("the chat rooms", () => {
  const chat = (id: string, characters: string[], created: number, title = "", said?: string): Chat => ({ ...EMPTY_SCENE, id, title, characters, character_id: characters[0], actions: {}, context: "", created, state: "idle", error: null, last: said ? { role: "user", text: said, created: created + 1000, character_id: null } : null })
  const [bar, sea, old] = [chat("bar", ["m", "t"], 100, "At the bar", "Another round?"), chat("sea", ["m"], 500), chat("old", ["m"], 50)]
  const people = [{ id: "m", name: "Mara", chats: [bar, sea, old] }, { id: "t", name: "Teo", chats: [bar] }]
  const rooms = roomsOf(people)
  expect(rooms.map((r) => r.id)).toEqual(["bar", "sea", "old"]) // each once, by what happened last
  const labels = roomLabels(rooms, people)
  expect(labels.get("bar")).toBe("At the bar")
  expect(labels.get("sea")).toMatch(/^Mara · /)
  expect(roomLabels([bar, sea], people).get("sea")).toBe("Mara")
  const found = (query: string) => findRooms(rooms, people, query).map((r) => r.id)
  expect([found(" "), found("teo"), found("mara ROUND"), found("mara nobody")]).toEqual([["bar", "sea", "old"], ["bar"], ["bar"], []])
})

test("what the narrator says before a message", () => {
  expect(narration("[The lights go out.] Who's there? [ It rains. ]")).toEqual(["The lights go out.", "It rains."])
  expect(narration("[Mara [the bartender] nods.]")).toEqual(["Mara [the bartender] nods."])
  for (const plain of ["Hi", "See [this page](https://example.com)", "a [] b", "a [b"]) expect(narration(plain)).toEqual([])
})

test("what is in a file", () => {
  expect(readSaved("a.json", '\ufeff{"type": "character", "name": "Mara"}').type).toBe("character")
  expect(readSaved("a.json", '{"type": "scenario"}').type).toBe("scenario")
  expect(() => readSaved("a.json", "{")).toThrow("a.json can't be read")
  for (const other of ["null", "[]", '{"type": "song"}']) expect(() => readSaved("a.json", other)).toThrow("a.json is neither a character nor a scenario")
})

test("what a system message leaves out", () => {
  const usual = { text: "You are {name}.\n\n{memories}", original: "", places: [{ name: "name", description: "The name", always: false }, { name: "format", description: "The form", always: true }, { name: "memories", description: "What it remembers", always: false }] }
  expect(unusedPlaces(usual.text, usual)).toEqual([])
  expect(unusedPlaces("You are {name}. No {memory}, no memories.", usual).map((p) => p.name)).toEqual(["memories"])
})
