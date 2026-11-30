/-
Replay a module with the unchanged lean4lean kernel, explicitly checking every
duplicate theorem body. Lean's module system can store a private theorem both
in a module and in one of its imports. The pinned upstream replay wrapper
rejects that duplicate name before checking its proof.

For a duplicate, require exactly the same theorem header as native Lean replay,
then check its original type and proof under a fresh audit name. References in
the proof retain their original meanings in the import environment. Nothing is
removed from the replay input and no checking option is disabled.
Copyright (c) 2026. Released under Apache 2.0.
-/
import Lean4Lean.Replay

open Lean

def prepareReplay (env : Kernel.Environment)
    (input : Std.HashMap Name ConstantInfo) :
    IO (Std.HashMap Name ConstantInfo × Array Json) := do
  let mut output := input
  let mut duplicates := #[]
  let mut serial := 0
  for (name, ci) in input.toList do
    if let some imported := env.find? name then
      let (.thmInfo info, .thmInfo old) := (ci, imported)
        | throw <| .userError s!"non-theorem duplicate: {name}"
      unless info.name == old.name && info.type == old.type &&
          info.levelParams == old.levelParams && info.all == old.all do
        throw <| .userError s!"duplicate theorem header differs: {name}"
      let mut fresh := Name.num `_verificationDuplicateTheorem serial
      while (env.find? fresh).isSome || input.contains fresh || output.contains fresh do
        serial := serial + 1
        fresh := Name.num `_verificationDuplicateTheorem serial
      serial := serial + 1
      output := (output.erase name).insert fresh (.thmInfo { info with name := fresh })
      duplicates := duplicates.push <| Json.mkObj [
        ("original", toJson name.toString), ("audit_name", toJson fresh.toString)]
  return (output, duplicates)

unsafe def main (args : List String) : IO UInt32 := do
  let [target] := args | throw <| .userError "usage: CheckDuplicateTheorems MODULE"
  initSearchPath (← findSysroot)
  let module := target.toName
  let mFile ← findOLean module
  let mut fnames := #[mFile]
  let sFile := OLeanLevel.server.adjustFileName mFile
  if ← sFile.pathExists then
    fnames := fnames.push sFile
    let pFile := OLeanLevel.private.adjustFileName mFile
    if ← pFile.pathExists then fnames := fnames.push pFile
  let parts ← readModuleDataParts fnames
  let some (mod, _) := parts[parts.size - 1]?
    | throw <| .userError "empty module data"
  let (_, s) ← (importModulesCore mod.imports).run
  let env ← match Kernel.Environment.finalizeImport s mod.imports module 0 with
    | .ok env => pure env
    | .error e => throw <| .userError <| ← (e.toMessageData {}).toString
  let mut original := {}
  for name in mod.constNames, ci in mod.constants do
    original := original.insert name ci
  let (newConstants, duplicates) ← prepareReplay env original
  let (count, env') ← Lean4Lean.Replay.replay { newConstants } env
  -- Name strings can still reference imported regions. Finish serialization
  -- while those regions are alive, then release them before printing.
  let result := Json.compress <| Json.mkObj [
    ("module", toJson target), ("engine", toJson "lean4lean-duplicates"),
    ("declarations", toJson count), ("duplicates", toJson duplicates),
    ("accepted", toJson true)]
  (Environment.ofKernelEnv env').freeRegions
  parts.map (·.2) |>.forM CompactedRegion.free
  IO.println result
  return 0
