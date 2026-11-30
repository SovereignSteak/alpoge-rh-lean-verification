/-
Exact-module driver for the unmodified Lean and lean4lean replay engines.
The Lean replay wrapper follows Lean v4.33.1 src/LeanChecker.lean.
Copyright (c) 2026. Released under Apache 2.0.
-/
import Lean.Replay
import Lean4Lean.Replay

open Lean

unsafe def replayLeanExact (module : Name) : IO Nat := do
  let mFile ← findOLean module
  let mut fnames := #[mFile]
  let sFile := OLeanLevel.server.adjustFileName mFile
  if ← sFile.pathExists then
    fnames := fnames.push sFile
    let pFile := OLeanLevel.private.adjustFileName mFile
    if ← pFile.pathExists then fnames := fnames.push pFile
  let parts ← readModuleDataParts fnames
  let some (mod, _) := parts[0]?
    | throw <| .userError "empty module data"
  let some (privateMod, _) := parts[parts.size - 1]?
    | throw <| .userError "empty private module data"
  let (_, s) ← importModulesCore mod.imports |>.run
  let env ← finalizeImport s mod.imports {} 0 false false (isModule := true)
  let mut newConstants := {}
  for name in privateMod.constNames, ci in privateMod.constants do
    newConstants := newConstants.insert name ci
  let count := newConstants.size
  let env' ← env.replay newConstants
  env'.freeRegions
  return count

unsafe def main (args : List String) : IO UInt32 := do
  initSearchPath (← findSysroot)
  let [engine, target] := args
    | throw <| .userError "usage: check-exact lean|lean4lean|lean4lean-high MODULE"
  let module := target.toName
  let count ← match engine with
    | "lean" => replayLeanExact module
    | "lean4lean" => Lean4Lean.Replay.replayFromImports module
    | "lean4lean-high" =>
      let fuel : Lean4Lean.FuelConfig := {
        whnf := 100000000000, whnfEager := 100000000000, lazyDelta := 100000000000 }
      Lean4Lean.Replay.replayFromImports module (fuel := fuel)
    | _ => throw <| .userError "unknown replay engine"
  IO.println <| Json.compress <| Json.mkObj [
    ("module", toJson target), ("engine", toJson engine),
    ("declarations", toJson count), ("accepted", toJson true)]
  return 0
