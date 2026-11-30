/- Read-only inventory for diagnosing replay count differences. -/
import Lean

open Lean

def kind (ci : ConstantInfo) : String :=
  match ci with
  | .axiomInfo _ => "axiom"
  | .defnInfo _ => "definition"
  | .thmInfo _ => "theorem"
  | .opaqueInfo _ => "opaque"
  | .quotInfo _ => "quotient"
  | .inductInfo _ => "inductive"
  | .ctorInfo _ => "constructor"
  | .recInfo _ => "recursor"

def main (args : List String) : IO UInt32 := do
  let [file] := args
    | throw <| IO.userError "usage: InspectModuleDeclarations MODULE.olean"
  let path : System.FilePath := file
  let mut files := #[path]
  for level in [OLeanLevel.server, OLeanLevel.private] do
    let next := level.adjustFileName path
    if ← next.pathExists then files := files.push next
  let parts ← readModuleDataParts files
  let some (mod, _) := parts[parts.size - 1]?
    | throw <| IO.userError "empty module"
  unless mod.constNames == mod.constants.map (·.name) do
    throw <| IO.userError "constant names disagree with declarations"
  let skipped := mod.constants.filter fun ci => ci.isUnsafe || ci.isPartial
  let mut rows := #[]
  for ci in mod.constants do
    let refs := ci.type.foldConsts ({} : NameSet) fun c s => s.insert c
    let refs := match ci.value? (allowOpaque := true) with
      | some e => e.foldConsts refs fun c s => s.insert c
      | none => refs
    rows := rows.push <| Json.mkObj [
      ("name", toJson ci.name.toString), ("kind", toJson (kind ci)),
      ("unsafe", toJson ci.isUnsafe), ("partial", toJson ci.isPartial),
      ("references_skipped", toJson <| (skipped.filter fun x => refs.contains x.name).map fun x => x.name.toString)]
  IO.println <| Json.compress <| Json.mkObj [
    ("file", toJson file), ("parts", toJson parts.size),
    ("stored_entries", toJson rows.size), ("declarations", toJson rows)]
  return 0
