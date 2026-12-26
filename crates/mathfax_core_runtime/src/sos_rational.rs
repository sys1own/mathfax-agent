//! Exact rational SOS / Positivstellensatz certificates and Nullstellensatz cofactors.
//!
//! Identity proved: sigma0 + sum_i sigma_i g_i + sum_j lambda_j h_j == F, with every sigma a sum of
//! squares with non-negative rational weights. Pipeline (Peyrl-Parrilo): float SDP proposal, rounding,
//! orthogonal projection onto the exact affine space, exact LDL^T, exact polynomial verification.

use crate::certificates::{fmt_q, ldlt_psd, monomials, nullspace, parse_q, q_int, solve_linear, Poly, Q};
use crate::clarabel_sdp::{solve_max_margin, MarginProblem};
use num_bigint::BigInt;
use num_traits::{Signed, ToPrimitive, Zero};
use serde_json::{json, Value};
use std::collections::BTreeSet;

pub struct SosProblem {
    pub nvars: usize,
    pub target: Poly,
    pub inequalities: Vec<Poly>,
    pub equalities: Vec<Poly>,
    pub degree: u32,
    /// Exact rational zeros of the target: used for facial reduction of the Gram bases.
    pub zeros: Vec<Vec<Q>>,
}

struct Block {
    weight: Poly,
    basis: Vec<Poly>,
}

fn blocks_for(p: &SosProblem) -> Vec<Block> {
    let mut one = Poly::zero();
    one.add_term(vec![0; p.nvars], q_int(1));
    let weights = std::iter::once(one).chain(p.inequalities.iter().cloned());
    let mut blocks = Vec::new();
    for g in weights {
        let gdeg = g.degree();
        if gdeg > p.degree {
            continue;
        }
        let mons = monomials(p.nvars, (p.degree - gdeg) / 2);
        // Kernel vectors: a square block must vanish at every zero of the target where its weight is nonzero.
        let rows: Vec<Vec<Q>> = p
            .zeros
            .iter()
            .filter(|z| !g.eval(z).is_zero())
            .map(|z| mons.iter().map(|m| Poly::monomial(m.clone(), q_int(1)).eval(z)).collect())
            .collect();
        let basis: Vec<Poly> = if rows.is_empty() {
            mons.iter().map(|m| Poly::monomial(m.clone(), q_int(1))).collect()
        } else {
            nullspace(&rows, mons.len())
                .into_iter()
                .map(|v| {
                    let mut q = Poly::zero();
                    for (m, c) in mons.iter().zip(v) {
                        q.add_term(m.clone(), c);
                    }
                    q
                })
                .collect()
        };
        if !basis.is_empty() {
            blocks.push(Block { weight: g, basis });
        }
    }
    blocks
}

fn round_to(x: f64, den: &BigInt) -> Q {
    let scaled = x * den.to_f64().unwrap_or(1.0);
    let n = if scaled.is_finite() { scaled.round() } else { 0.0 };
    Q::new(BigInt::from(n as i128), den.clone())
}

pub fn solve_sos(p: &SosProblem) -> Result<Value, String> {
    let blocks = blocks_for(p);
    if blocks.is_empty() {
        return Ok(json!({"status": "INFEASIBLE_RELAXATION", "reason": "empty Gram basis"}));
    }
    // Unknown layout: upper triangle of every block (column-major), then multiplier coefficients.
    let mut columns: Vec<Poly> = Vec::new();
    for block in &blocks {
        let k = block.basis.len();
        for col in 0..k {
            for r in 0..=col {
                let mut term = block.basis[r].mul(&block.basis[col]).mul(&block.weight);
                if r != col {
                    let copy = term.clone();
                    term.add_scaled(&copy, &q_int(1));
                }
                columns.push(term);
            }
        }
    }
    let n_gram = columns.len();
    let mut multiplier_mons: Vec<(usize, Vec<u32>)> = Vec::new();
    for (j, h) in p.equalities.iter().enumerate() {
        if h.degree() > p.degree {
            continue;
        }
        for m in monomials(p.nvars, p.degree - h.degree()) {
            columns.push(Poly::monomial(m.clone(), q_int(1)).mul(h));
            multiplier_mons.push((j, m));
        }
    }
    let mut support: BTreeSet<Vec<u32>> = p.target.terms.keys().cloned().collect();
    for c in &columns {
        support.extend(c.terms.keys().cloned());
    }
    let support: Vec<Vec<u32>> = support.into_iter().collect();
    let e: Vec<Vec<Q>> = support
        .iter()
        .map(|m| columns.iter().map(|c| c.terms.get(m).cloned().unwrap_or_else(Q::zero)).collect())
        .collect();
    let f: Vec<Q> = support.iter().map(|m| p.target.terms.get(m).cloned().unwrap_or_else(Q::zero)).collect();
    if solve_linear(&e, &f, columns.len()).is_none() {
        return Ok(json!({"status": "INFEASIBLE_RELAXATION", "reason": "linear identity has no solution at this degree",
                         "float_feasible": false, "degree": p.degree}));
    }
    let ef: Vec<Vec<f64>> = e.iter().map(|r| r.iter().map(|v| v.to_f64().unwrap_or(0.0)).collect()).collect();
    let ff: Vec<f64> = f.iter().map(|v| v.to_f64().unwrap_or(0.0)).collect();
    let sizes: Vec<usize> = blocks.iter().map(|b| b.basis.len()).collect();
    let sol = solve_max_margin(&MarginProblem { equalities: &ef, rhs: &ff, block_sizes: &sizes, n_unknowns: columns.len() })?;
    let diag = json!({"solver": "clarabel-0.11", "float_status": sol.status, "float_margin": sol.margin,
                      "float_feasible": sol.float_feasible, "degree": p.degree});
    let fail = |reason: &str| {
        let mut out = diag.clone();
        out["status"] = json!(if sol.float_feasible { "ROUNDING_FAILED" } else { "INFEASIBLE_RELAXATION" });
        out["reason"] = json!(reason);
        Ok(out)
    };
    if !sol.float_feasible {
        return fail("float SDP found no positive-semidefinite solution");
    }

    let dens: Vec<BigInt> = (1..=31u64).map(BigInt::from).chain((5..=40u32).map(|k| BigInt::from(1u8) << k)).collect();
    // E E^T is shared by all rounding attempts.
    let m_rows = e.len();
    let eet: Vec<Vec<Q>> = (0..m_rows)
        .map(|i| {
            (0..m_rows)
                .map(|j| {
                    let mut s = Q::zero();
                    for (a, b) in e[i].iter().zip(&e[j]) {
                        if !a.is_zero() && !b.is_zero() {
                            s += a * b;
                        }
                    }
                    s
                })
                .collect()
        })
        .collect();
    for den in &dens {
        let mut x: Vec<Q> = sol.x.iter().map(|v| round_to(*v, den)).collect();
        let residual: Vec<Q> = e
            .iter()
            .zip(&f)
            .map(|(row, rhs)| {
                let mut s = -rhs.clone();
                for (a, v) in row.iter().zip(&x) {
                    if !a.is_zero() {
                        s += a * v;
                    }
                }
                s
            })
            .collect();
        let Some(mu) = solve_linear(&eet, &residual, m_rows) else { continue };
        for (j, xj) in x.iter_mut().enumerate() {
            for (row, m) in e.iter().zip(&mu) {
                if !row[j].is_zero() && !m.is_zero() {
                    *xj -= &row[j] * m;
                }
            }
        }
        let mut offset = 0;
        let mut factored = Vec::new();
        let mut psd = true;
        for block in &blocks {
            let k = block.basis.len();
            let mut s = vec![vec![Q::zero(); k]; k];
            for col in 0..k {
                for r in 0..=col {
                    s[r][col] = x[offset].clone();
                    s[col][r] = x[offset].clone();
                    offset += 1;
                }
            }
            match ldlt_psd(&s) {
                Some(ld) => factored.push(ld),
                None => {
                    psd = false;
                    break;
                }
            }
        }
        if !psd {
            continue;
        }
        let mut out_blocks = Vec::new();
        for (block, (l, d)) in blocks.iter().zip(factored) {
            let mut squares = Vec::new();
            for k in 0..d.len() {
                if d[k].is_zero() {
                    continue;
                }
                let mut q = Poly::zero();
                for (i, row) in l.iter().enumerate() {
                    q.add_scaled(&block.basis[i], &row[k]);
                }
                squares.push((d[k].clone(), q));
            }
            out_blocks.push((block.weight.clone(), squares));
        }
        let mut lambdas: Vec<Poly> = vec![Poly::zero(); p.equalities.len()];
        for (idx, (j, m)) in multiplier_mons.iter().enumerate() {
            lambdas[*j].add_term(m.clone(), x[n_gram + idx].clone());
        }
        verify_identity(&p.target, &out_blocks, &p.equalities, &lambdas)?;
        let mut out = diag.clone();
        out["status"] = json!("CERTIFIED");
        out["denominator"] = json!(den.to_string());
        out["rounding_max_denom_log2"] = json!(if *den <= BigInt::from(31) { 0 } else { den.bits() - 1 });
        out["blocks"] = Value::Array(
            out_blocks
                .iter()
                .map(|(g, sq)| {
                    json!({"weight": g.to_json(), "squares": sq.iter().map(|(c, q)| {
                        json!({"c": fmt_q(c), "poly": q.to_json()})
                    }).collect::<Vec<_>>()})
                })
                .collect(),
        );
        out["multipliers"] = Value::Array(lambdas.iter().map(Poly::to_json).collect());
        out["identity_residual_is_zero"] = json!(true);
        return Ok(out);
    }
    fail("no rounding denominator produced an exact positive-semidefinite Gram matrix")
}

type Squares = Vec<(Q, Poly)>;

pub fn verify_identity(target: &Poly, blocks: &[(Poly, Squares)], eqs: &[Poly], lambdas: &[Poly]) -> Result<(), String> {
    let mut total = Poly::zero();
    for (g, squares) in blocks {
        for (c, q) in squares {
            if c.is_negative() {
                return Err("negative square weight".to_string());
            }
            total.add_scaled(&q.mul(q).mul(g), c);
        }
    }
    for (h, l) in eqs.iter().zip(lambdas) {
        total.add_scaled(&l.mul(h), &q_int(1));
    }
    if total != *target {
        return Err("polynomial identity does not hold exactly".to_string());
    }
    Ok(())
}

/// Lagrange four-square decomposition of a non-negative integer (used to exhibit square weights).
pub fn four_squares(n: u64) -> Option<[u64; 4]> {
    let isqrt = |v: u64| {
        let mut r = (v as f64).sqrt() as u64;
        while r.saturating_mul(r) > v {
            r -= 1;
        }
        while (r + 1).saturating_mul(r + 1) <= v {
            r += 1;
        }
        r
    };
    if n > 1u64 << 44 {
        return None;
    }
    let mut a = isqrt(n);
    loop {
        let r1 = n - a * a;
        let mut b = isqrt(r1).min(a);
        loop {
            let r2 = r1 - b * b;
            let mut c = isqrt(r2).min(b);
            loop {
                let r3 = r2 - c * c;
                let d = isqrt(r3);
                if d * d == r3 {
                    return Some([a, b, c, d]);
                }
                if c == 0 || c * c * 2 < r2 {
                    break;
                }
                c -= 1;
            }
            if b == 0 || b * b * 3 < r1 {
                break;
            }
            b -= 1;
        }
        if a == 0 || a * a * 4 < n {
            break;
        }
        a -= 1;
    }
    None
}

/// Solve sum_i a_i f_i == 1 with deg(a_i) <= degree, by exact linear algebra.
pub fn nullstellensatz(nvars: usize, eqs: &[Poly], degree: u32) -> Option<Vec<Poly>> {
    let mons = monomials(nvars, degree);
    let mut columns = Vec::new();
    for f in eqs {
        for m in &mons {
            columns.push(Poly::monomial(m.clone(), q_int(1)).mul(f));
        }
    }
    let mut support: BTreeSet<Vec<u32>> = [vec![0; nvars]].into_iter().collect();
    for c in &columns {
        support.extend(c.terms.keys().cloned());
    }
    let zero = vec![0u32; nvars];
    let e: Vec<Vec<Q>> = support
        .iter()
        .map(|m| columns.iter().map(|c| c.terms.get(m).cloned().unwrap_or_else(Q::zero)).collect())
        .collect();
    let b: Vec<Q> = support.iter().map(|m| if *m == zero { q_int(1) } else { Q::zero() }).collect();
    let x = solve_linear(&e, &b, columns.len())?;
    let mut out = Vec::new();
    for i in 0..eqs.len() {
        let mut a = Poly::zero();
        for (k, m) in mons.iter().enumerate() {
            a.add_term(m.clone(), x[i * mons.len() + k].clone());
        }
        out.push(a);
    }
    let mut total = Poly::zero();
    for (a, f) in out.iter().zip(eqs) {
        total.add_scaled(&a.mul(f), &q_int(1));
    }
    (total == Poly::monomial(zero, q_int(1))).then_some(out)
}

pub fn parse_zeros(value: &Value, nvars: usize) -> Result<Vec<Vec<Q>>, String> {
    let Some(arr) = value.as_array() else { return Ok(Vec::new()) };
    arr.iter()
        .map(|z| {
            let coords = z.as_array().filter(|c| c.len() == nvars).ok_or("bad zero point")?;
            coords.iter().map(|v| parse_q(v.as_str().ok_or("zero coordinate must be a string")?)).collect()
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn poly(nvars: usize, terms: &[(&[u32], i64)]) -> Poly {
        let mut p = Poly::zero();
        for (m, c) in terms {
            assert_eq!(m.len(), nvars);
            p.add_term(m.to_vec(), q_int(*c));
        }
        p
    }

    #[test]
    fn putinar_infeasibility_certifies_exactly() {
        // x^4 + y^4 - 1 = 0 and 4 x^2 y^2 - 3 >= 0 have no common real point.
        let p = SosProblem {
            nvars: 2,
            target: poly(2, &[(&[0, 0], -1)]),
            inequalities: vec![poly(2, &[(&[2, 2], 4), (&[0, 0], -3)])],
            equalities: vec![poly(2, &[(&[4, 0], 1), (&[0, 4], 1), (&[0, 0], -1)])],
            degree: 4,
            zeros: vec![],
        };
        assert_eq!(solve_sos(&p).unwrap()["status"], "CERTIFIED");
    }

    #[test]
    fn float_feasible_but_false_sos_is_rejected_exactly() {
        // (x^2 - 1)^2 - 1e-7 is negative at x = 1: no rounding may certify it.
        let mut target = poly(1, &[(&[4], 1), (&[2], -2), (&[0], 1)]);
        target.add_term(vec![0], parse_q("-1/10000000").unwrap());
        let p = SosProblem { nvars: 1, target, inequalities: vec![], equalities: vec![], degree: 4, zeros: vec![] };
        assert_ne!(solve_sos(&p).unwrap()["status"], "CERTIFIED");
    }

    #[test]
    fn nullstellensatz_cofactors() {
        let eqs = vec![
            poly(2, &[(&[2, 0], 1), (&[0, 0], -1)]),
            poly(2, &[(&[1, 1], 1), (&[0, 0], -1)]),
            poly(2, &[(&[1, 0], 1), (&[0, 1], 1)]),
        ];
        assert!((0..3).any(|d| nullstellensatz(2, &eqs, d).is_some()));
    }

    #[test]
    fn four_square_decomposition() {
        for n in [0u64, 1, 7, 15, 23, 1000003] {
            let [a, b, c, d] = four_squares(n).unwrap();
            assert_eq!(a * a + b * b + c * c + d * d, n);
        }
    }
}
