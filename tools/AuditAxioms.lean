/-
Trace axioms directly through stored kernel declarations, without consulting
the cached axiom environment extension. This is separate from kernel replay.
Copyright (c) 2026. Released under Apache 2.0.
-/
import Lean

open Lean

def traceAxiomsDirect (env : Environment) (target : Name) : Except String (Array Name × Nat) := Id.run do
  let mut pending := #[target]
  let mut seen : NameSet := {}
  let mut axioms : NameSet := {}
  while !pending.isEmpty do
    let name := pending.back!
    pending := pending.pop
    if seen.contains name then continue
    seen := seen.insert name
    let some ci := env.checked.get.find? name
      | return .error s!"missing declaration {name}"
    if ci.isAxiom then axioms := axioms.insert name
    pending := pending ++ ci.type.getUsedConstants
    if let some value := ci.value? true then
      pending := pending ++ value.getUsedConstants
    if let .inductInfo info := ci then
      pending := pending ++ info.ctors.toArray
  return .ok (axioms.toArray.qsort Name.lt, seen.size)

def axiomOrigin (env : Environment) (name : Name) : String :=
  match env.getModuleIdxFor? name with
  | none => "<unknown>"
  | some idx =>
    match env.header.modules[idx.toNat]? with
    | none => "<unknown>"
    | some entry => entry.module.toString

unsafe def main (args : List String) : IO UInt32 := do
  let module :: targets := args
    | throw <| IO.userError "usage: AuditAxioms MODULE TARGET [TARGET ...]"
  if targets.isEmpty then throw <| IO.userError "at least one target is required"
  initSearchPath (← findSysroot)
  withImportModules #[{ module := module.toName }] {} fun env => do
    let mut inventory : Array (Name × String) := #[]
    for (name, ci) in env.checked.get.constants do
      if ci.isAxiom then inventory := inventory.push (name, axiomOrigin env name)
    inventory := inventory.qsort fun a b => Name.lt a.1 b.1
    let allowed := #[``propext, ``Quot.sound, ``Classical.choice]
    let mut accepted := true
    let mut results := #[]
    for target in targets do
      let .ok (axioms, visited) := traceAxiomsDirect env target.toName
        | throw <| IO.userError s!"failed to trace {target}: missing declaration"
      let permitted := axioms.all allowed.contains
      accepted := accepted && permitted
      results := results.push <| Json.mkObj [
        ("target", toJson target), ("axioms", toJson (axioms.map (·.toString))),
        ("visited_declarations", toJson visited), ("permitted", toJson permitted)]
    IO.println <| Json.compress <| Json.mkObj [
      ("accepted", toJson accepted), ("module", toJson module),
      ("cached_axiom_extension_used", toJson false), ("targets", toJson results),
      ("environment_axioms", toJson (inventory.map fun (name, origin) =>
        Json.mkObj [("name", toJson name.toString), ("module", toJson origin)]))]
    return if accepted then 0 else 1
