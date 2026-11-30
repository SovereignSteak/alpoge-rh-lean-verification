/-
Compare stored kernel declarations in two versions of one module.
Environment extensions and compiler IR are deliberately outside this comparison.
Copyright (c) 2026. Released under Apache 2.0.
-/
import Lean

open Lean

deriving instance BEq for QuotKind, QuotVal, InductiveVal, ConstantInfo

def readParts (file : System.FilePath) : IO (Array (ModuleData × CompactedRegion)) := do
  let mut files := #[file]
  for level in [OLeanLevel.server, OLeanLevel.private] do
    let next := level.adjustFileName file
    if ← next.pathExists then files := files.push next
  readModuleDataParts files

def compareParts (left right : Array (ModuleData × CompactedRegion)) : IO Json := do
  let mut differences : Array Json := #[]
  let mut checked := 0
  if left.size != right.size then
    differences := differences.push <| Json.mkObj [("reason", toJson "part count differs")]
  for i in [:min left.size right.size] do
    let some (a, _) := left[i]?
      | throw <| IO.userError "missing left part"
    let some (b, _) := right[i]?
      | throw <| IO.userError "missing right part"
    if a.isModule != b.isModule || a.imports != b.imports then
      differences := differences.push <| Json.mkObj [
        ("part", toJson i), ("reason", toJson "module flag or imports differ")]
    if a.constNames != a.constants.map (·.name) || b.constNames != b.constants.map (·.name) then
      throw <| IO.userError "constant names disagree with declaration array"
    let mut others : NameMap ConstantInfo := {}
    for ci in b.constants do
      if others.contains ci.name then throw <| IO.userError "duplicate right declaration"
      others := others.insert ci.name ci
    let mut seen : NameSet := {}
    for ci in a.constants do
      if seen.contains ci.name then throw <| IO.userError "duplicate left declaration"
      seen := seen.insert ci.name
      checked := checked + 1
      match others.find? ci.name with
      | none => differences := differences.push <| Json.mkObj [
          ("part", toJson i), ("name", toJson ci.name.toString),
          ("reason", toJson "missing right declaration")]
      | some cj =>
        if ci != cj then
          differences := differences.push <| Json.mkObj [
            ("part", toJson i), ("name", toJson ci.name.toString),
            ("reason", toJson "constant information differs"),
            ("type_equal", toJson (ci.type == cj.type)),
            ("value_equal", toJson (ci.value? true == cj.value? true)),
            ("unsafe_left", toJson ci.isUnsafe), ("unsafe_right", toJson cj.isUnsafe)]
    for ci in b.constants do
      if !seen.contains ci.name then
        differences := differences.push <| Json.mkObj [
          ("part", toJson i), ("name", toJson ci.name.toString),
          ("reason", toJson "missing left declaration")]
  return Json.mkObj [
    ("accepted", toJson differences.isEmpty), ("parts", toJson left.size),
    ("declaration_entries_checked", toJson checked), ("differences", toJson differences)]

def main (args : List String) : IO UInt32 := do
  let [left, right] := args
    | throw <| IO.userError "usage: CompareCacheDeclarations LEFT.olean RIGHT.olean"
  let a ← readParts left
  let b ← readParts right
  let result ← compareParts a b
  IO.println result.compress
  return if (result.getObjValAs? Bool "accepted").toOption == some true then 0 else 1
