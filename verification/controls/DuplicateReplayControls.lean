import CheckDuplicateTheorems

open Lean

#eval show IO Unit from do
  initSearchPath (← findSysroot)
  let mode := (← IO.getEnv "DUPLICATE_CONTROL").getD "valid"
  Lean.withImportModules #[{ module := `Valid }] {} (trustLevel := 0) fun imported => do
    let env := imported.toKernelEnv
    let some (.thmInfo original) := env.find? `controlValid
      | throw <| .userError "fixture theorem missing"
    let info := if mode == "bad-body" then { original with value := mkNatLit 0 }
      else if mode == "bad-header" then { original with type := mkConst ``False }
      else original
    let ci := if mode == "non-theorem" then
        ConstantInfo.axiomInfo {
          name := info.name
          levelParams := info.levelParams
          type := info.type
          isUnsafe := false }
      else ConstantInfo.thmInfo info
    let mut input := ({} : Std.HashMap Name ConstantInfo).insert info.name ci
    if mode == "collision" then
      let reserved := Name.num `_verificationDuplicateTheorem 0
      input := input.insert reserved (.thmInfo { original with name := reserved })
    let (newConstants, duplicates) ← prepareReplay env input
    unless newConstants.size == input.size && duplicates.size == 1 do
      throw <| .userError "lost declarations or duplicate"
    let (count, _) ← Lean4Lean.Replay.replay { newConstants } env
    unless count == input.size do throw <| .userError "not every proof was checked"
    IO.println <| Json.compress <| Json.mkObj [
      ("control", toJson mode), ("accepted", toJson true),
      ("declarations", toJson count), ("duplicates", toJson duplicates)]
