namespace MathfaxLrat

def litSat (σ : Nat → Bool) (l : Int) : Bool :=
  if 0 < l then σ l.toNat else !σ (-l).toNat

def clauseSat (σ : Nat → Bool) (c : List Int) : Bool := c.any (litSat σ)

theorem litSat_neg (σ : Nat → Bool) (l : Int) (h : l ≠ 0) : litSat σ (-l) = !litSat σ l := by
  unfold litSat
  by_cases hl : 0 < l
  · have h1 : ¬ 0 < -l := by omega
    have h2 : - -l = l := by omega
    rw [ite_eq_right h1, ite_eq_left hl, h2]
  · have h1 : 0 < -l := by omega
    rw [ite_eq_left h1, ite_eq_right hl, Bool.not_not]

def lookup (db : List (Nat × List Int)) (i : Nat) : Option (List Int) :=
  match db with
  | [] => none
  | (j, c) :: rest => if j == i then some c else lookup rest i

theorem lookup_mem {db : List (Nat × List Int)} {i : Nat} {c : List Int} (h : lookup db i = some c) :
    ∃ j, (j, c) ∈ db := by
  induction db with
  | nil => simp [lookup] at h
  | cons p rest ih =>
    obtain ⟨j, d⟩ := p
    simp only [lookup] at h
    split at h
    · injection h with h; subst h; exact ⟨j, List.mem_cons_self⟩
    · obtain ⟨k, hk⟩ := ih h; exact ⟨k, List.mem_cons_of_mem _ hk⟩

/-- Unit propagation along the hint chain; `F` holds literals already known false. -/
def rup (db : List (Nat × List Int)) (F : List Int) : List Nat → Bool
  | [] => false
  | h :: hs =>
    match lookup db h with
    | none => false
    | some d =>
      match d.filter (fun l => !F.contains l) with
      | [] => true
      | l :: rest =>
        if l != 0 && rest.all (· == l) then rup db ((-l) :: F) hs else false

theorem rup_sound (σ : Nat → Bool) (db : List (Nat × List Int))
    (hdb : ∀ p ∈ db, clauseSat σ p.2 = true) :
    ∀ (hs : List Nat) (F : List Int), (∀ l ∈ F, litSat σ l = false) → rup db F hs = true → False := by
  intro hs
  induction hs with
  | nil => intro F _ h; simp [rup] at h
  | cons h hs ih =>
    intro F hF hr
    simp only [rup] at hr
    split at hr
    · exact Bool.noConfusion hr
    · rename_i d hd
      obtain ⟨j, hj⟩ := lookup_mem hd
      have hsat := hdb _ hj
      simp only [clauseSat, List.any_eq_true] at hsat
      obtain ⟨t, ht, htrue⟩ := hsat
      have htF : F.contains t = false := by
        cases hc : F.contains t
        · rfl
        · have := hF t (List.contains_iff_mem.mp hc); rw [this] at htrue; exact Bool.noConfusion htrue
      have htfil : t ∈ d.filter (fun l => !F.contains l) := List.mem_filter.mpr ⟨ht, by simp only [htF]; rfl⟩
      split at hr
      · rename_i hnil; rw [hnil] at htfil; cases htfil
      · rename_i l rest hcons
        split at hr
        · rename_i hcond
          simp only [Bool.and_eq_true, bne_iff_ne, List.all_eq_true, beq_iff_eq] at hcond
          obtain ⟨hl0, hrest⟩ := hcond
          have htl : t = l := by
            rw [hcons] at htfil
            cases htfil with
            | head => rfl
            | tail _ hm => exact hrest t hm
          subst htl
          refine ih ((-t) :: F) ?_ hr
          intro x hx
          cases hx with
          | head => rw [litSat_neg σ t hl0, htrue]; rfl
          | tail _ hm => exact hF x hm
        · exact Bool.noConfusion hr

def check (db : List (Nat × List Int)) : List (Nat × List Int × List Nat) → Bool
  | [] => false
  | (i, c, hs) :: rest =>
    if c.all (· != 0) && rup db c hs then
      match c with
      | [] => true
      | _ => check ((i, c) :: db) rest
    else false

theorem check_sound (σ : Nat → Bool) :
    ∀ (steps : List (Nat × List Int × List Nat)) (db : List (Nat × List Int)),
      (∀ p ∈ db, clauseSat σ p.2 = true) → check db steps = true → False := by
  intro steps
  induction steps with
  | nil => intro db _ h; simp [check] at h
  | cons s rest ih =>
    intro db hdb h
    obtain ⟨i, c, hs⟩ := s
    simp only [check] at h
    split at h
    · rename_i hc
      simp only [Bool.and_eq_true, List.all_eq_true, bne_iff_ne] at hc
      obtain ⟨hnz, hr⟩ := hc
      have hcsat : clauseSat σ c = true := by
        cases hcs : clauseSat σ c
        · exfalso
          have hF : ∀ l ∈ c, litSat σ l = false := by
            intro l hl
            cases hls : litSat σ l
            · rfl
            · have : clauseSat σ c = true := by
                simp only [clauseSat, List.any_eq_true]; exact ⟨l, hl, hls⟩
              rw [hcs] at this; exact Bool.noConfusion this
          exact rup_sound σ db hdb hs c hF hr
        · rfl
      cases c with
      | nil => simp [clauseSat] at hcsat
      | cons a as =>
        refine ih ((i, a :: as) :: db) ?_ h
        intro p hp
        cases hp with
        | head => exact hcsat
        | tail _ hm => exact hdb p hm
    · exact Bool.noConfusion h

def numbered (n : Nat) : List (List Int) → List (Nat × List Int)
  | [] => []
  | c :: cs => (n, c) :: numbered (n + 1) cs

theorem numbered_mem {n : Nat} {cs : List (List Int)} {p : Nat × List Int} (h : p ∈ numbered n cs) : p.2 ∈ cs := by
  induction cs generalizing n with
  | nil => cases h
  | cons c cs ih =>
    cases h with
    | head => exact List.mem_cons_self
    | tail _ hm => exact List.mem_cons_of_mem _ (ih hm)

theorem unsat_of_check (cnf : List (List Int)) (steps : List (Nat × List Int × List Nat))
    (h : check (numbered 1 cnf) steps = true) (σ : Nat → Bool) (hσ : ∀ c ∈ cnf, clauseSat σ c = true) : False :=
  check_sound σ steps _ (fun _ hp => hσ _ (numbered_mem hp)) h

def var (k v j : Nat) : Int := ((v * k + j + 1 : Nat) : Int)

def encode (n k : Nat) (edges : List (List Nat)) : List (List Int) :=
  (List.range n).map (fun v => (List.range k).map (var k v)) ++
  edges.flatMap (fun e => (List.range k).map (fun j => e.map (fun v => -(var k v j))))

def Proper (n k : Nat) (edges : List (List Nat)) (c : Nat → Nat) : Prop :=
  (∀ v, v < n → c v < k) ∧ (∀ e ∈ edges, ¬ (∀ v ∈ e, ∀ w ∈ e, c v = c w))

theorem no_coloring (n k : Nat) (edges : List (List Nat)) (steps : List (Nat × List Int × List Nat))
    (hne : ∀ e ∈ edges, e ≠ [])
    (h : check (numbered 1 (encode n k edges)) steps = true) : ∀ c : Nat → Nat, ¬ Proper n k edges c := by
  intro c ⟨hr, he⟩
  refine unsat_of_check _ _ h (fun i => decide (c ((i - 1) / k) = (i - 1) % k)) ?_
  have pos : ∀ v j, j < k → litSat (fun i => decide (c ((i - 1) / k) = (i - 1) % k)) (var k v j) = decide (c v = j) := by
    intro v j hj
    have hp : (0:Int) < var k v j := by unfold var; exact Int.natCast_pos.mpr (by omega)
    have ht : (var k v j).toNat - 1 = v * k + j := by unfold var; rw [Int.toNat_natCast]; omega
    have hk : 0 < k := by omega
    have hd : (v * k + j) / k = v := by
      rw [Nat.add_comm, Nat.add_mul_div_right _ _ hk, Nat.div_eq_of_lt hj, Nat.zero_add]
    have hm : (v * k + j) % k = j := by
      rw [Nat.add_comm, Nat.add_mul_mod_self_right, Nat.mod_eq_of_lt hj]
    unfold litSat; rw [ite_eq_left hp]; dsimp only; rw [ht, hd, hm]
  intro cl hcl
  unfold encode at hcl
  rcases List.mem_append.mp hcl with hcl | hcl
  · obtain ⟨v, hv, rfl⟩ := List.mem_map.mp hcl
    have hv' : v < n := List.mem_range.mp hv
    have hcv := hr v hv'
    simp only [clauseSat, List.any_eq_true]
    exact ⟨var k v (c v), List.mem_map.mpr ⟨c v, List.mem_range.mpr hcv, rfl⟩, by rw [pos v (c v) hcv]; simp⟩
  · obtain ⟨e, hein, hcl⟩ := List.mem_flatMap.mp hcl
    obtain ⟨j, hj, rfl⟩ := List.mem_map.mp hcl
    have hj' : j < k := List.mem_range.mp hj
    cases hs : clauseSat (fun i => decide (c ((i - 1) / k) = (i - 1) % k)) (e.map (fun v => -(var k v j))) with
    | true => rfl
    | false =>
      exfalso
      apply he e hein
      have all : ∀ v ∈ e, c v = j := by
        intro v hv
        refine Classical.byContradiction (fun hne' => ?_)
        have : clauseSat (fun i => decide (c ((i - 1) / k) = (i - 1) % k)) (e.map (fun v => -(var k v j))) = true := by
          simp only [clauseSat, List.any_eq_true]
          refine ⟨-(var k v j), List.mem_map.mpr ⟨v, hv, rfl⟩, ?_⟩
          have nz : var k v j ≠ 0 := by unfold var; exact Int.ne_of_gt (Int.natCast_pos.mpr (by omega))
          rw [litSat_neg _ _ nz, pos v j hj']; simp [hne']
        rw [hs] at this; exact Bool.noConfusion this
      intro v hv w hw
      rw [all v hv, all w hw]

end MathfaxLrat
