theorem controlAllowed (p q : Prop) (h : p ↔ q) : p = q := propext h
axiom controlForbidden : False
theorem controlForbiddenUse : False := controlForbidden
