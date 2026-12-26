//! Outward-rounded interval Krawczyk test for square polynomial systems (pure `std` arithmetic).
//!
//! If K(X) lies strictly inside X, the system has exactly one root in X. Every float operation is widened
//! by one ulp on each side, so the computed enclosure always contains the exact one.

use crate::certificates::{Poly, Q};
use num_traits::ToPrimitive;

#[derive(Clone, Copy, Debug)]
pub struct Iv {
    pub lo: f64,
    pub hi: f64,
}

impl Iv {
    pub fn point(x: f64) -> Iv {
        Iv { lo: x, hi: x }
    }

    /// Enclosure of an exact rational.
    pub fn from_q(q: &Q) -> Iv {
        let f = q.to_f64().unwrap_or(f64::NAN);
        Iv { lo: f.next_down(), hi: f.next_up() }
    }

    fn out(lo: f64, hi: f64) -> Iv {
        Iv { lo: lo.next_down(), hi: hi.next_up() }
    }

    pub fn add(self, o: Iv) -> Iv {
        Iv::out(self.lo + o.lo, self.hi + o.hi)
    }

    pub fn sub(self, o: Iv) -> Iv {
        Iv::out(self.lo - o.hi, self.hi - o.lo)
    }

    pub fn mul(self, o: Iv) -> Iv {
        let c = [self.lo * o.lo, self.lo * o.hi, self.hi * o.lo, self.hi * o.hi];
        let lo = c.iter().copied().fold(f64::INFINITY, f64::min);
        let hi = c.iter().copied().fold(f64::NEG_INFINITY, f64::max);
        Iv::out(lo, hi)
    }

    pub fn mag(self) -> f64 {
        self.lo.abs().max(self.hi.abs())
    }
}

fn eval(p: &Poly, x: &[Iv]) -> Iv {
    let mut total = Iv::point(0.0);
    for (m, c) in &p.terms {
        let mut term = Iv::from_q(c);
        for (i, e) in m.iter().enumerate() {
            for _ in 0..*e {
                term = term.mul(x[i]);
            }
        }
        total = total.add(term);
    }
    total
}

fn derivative(p: &Poly, var: usize) -> Poly {
    let mut out = Poly::zero();
    for (m, c) in &p.terms {
        if m[var] == 0 {
            continue;
        }
        let mut dm = m.clone();
        dm[var] -= 1;
        out.add_term(dm, c * crate::certificates::q_int(m[var] as i64));
    }
    out
}

fn invert(a: &[Vec<f64>]) -> Option<Vec<Vec<f64>>> {
    let n = a.len();
    let mut m: Vec<Vec<f64>> = a
        .iter()
        .enumerate()
        .map(|(i, r)| {
            let mut row = r.clone();
            row.extend((0..n).map(|j| if i == j { 1.0 } else { 0.0 }));
            row
        })
        .collect();
    for col in 0..n {
        let p = (col..n).max_by(|&a, &b| m[a][col].abs().total_cmp(&m[b][col].abs()))?;
        if m[p][col].abs() < 1e-300 {
            return None;
        }
        m.swap(col, p);
        let d = m[col][col];
        for v in m[col].iter_mut() {
            *v /= d;
        }
        let pivot = m[col].clone();
        for (r, row) in m.iter_mut().enumerate() {
            if r != col {
                let f = row[col];
                for (v, pv) in row.iter_mut().zip(&pivot) {
                    *v -= f * pv;
                }
            }
        }
    }
    Some(m.into_iter().map(|r| r[n..].to_vec()).collect())
}

pub struct KrawczykResult {
    pub image: Vec<Iv>,
    pub strict_interior: bool,
    pub excluded: bool,
    pub contraction_upper: f64,
}

pub fn krawczyk(system: &[Poly], boxx: &[(Q, Q)]) -> Result<KrawczykResult, String> {
    let n = boxx.len();
    if system.len() != n || n == 0 {
        return Err("Krawczyk needs a square system".to_string());
    }
    // Inner hull of the declared box: containment in it implies containment in the exact rational box.
    let x: Vec<Iv> = boxx
        .iter()
        .map(|(lo, hi)| Iv { lo: Iv::from_q(lo).hi, hi: Iv::from_q(hi).lo })
        .collect();
    if x.iter().any(|v| !(v.lo < v.hi)) {
        return Err("degenerate box".to_string());
    }
    let mid: Vec<f64> = x.iter().map(|v| 0.5 * (v.lo + v.hi)).collect();
    let mid_iv: Vec<Iv> = mid.iter().map(|&m| Iv::point(m)).collect();
    let jac: Vec<Vec<Poly>> = system.iter().map(|f| (0..n).map(|j| derivative(f, j)).collect()).collect();
    let jmid: Vec<Vec<f64>> = jac
        .iter()
        .map(|row| {
            row.iter()
                .map(|p| {
                    let v = eval(p, &mid_iv);
                    0.5 * (v.lo + v.hi)
                })
                .collect()
        })
        .collect();
    let y = invert(&jmid).ok_or("singular midpoint Jacobian")?;
    let jx: Vec<Vec<Iv>> = jac.iter().map(|row| row.iter().map(|p| eval(p, &x)).collect()).collect();
    let fm: Vec<Iv> = system.iter().map(|f| eval(f, &mid_iv)).collect();
    let mut image = Vec::new();
    let mut norm: f64 = 0.0;
    for i in 0..n {
        let mut k = Iv::point(mid[i]);
        for j in 0..n {
            k = k.sub(Iv::point(y[i][j]).mul(fm[j]));
        }
        let mut row_sum = Iv::point(0.0);
        for j in 0..n {
            let mut r = Iv::point(if i == j { 1.0 } else { 0.0 });
            for l in 0..n {
                r = r.sub(Iv::point(y[i][l]).mul(jx[l][j]));
            }
            row_sum = row_sum.add(Iv::point(r.mag()));
            k = k.add(r.mul(x[j].sub(Iv::point(mid[j]))));
        }
        norm = norm.max(row_sum.hi);
        image.push(k);
    }
    let strict = image.iter().zip(&x).all(|(k, v)| k.lo > v.lo && k.hi < v.hi);
    let excluded = image.iter().zip(&x).any(|(k, v)| k.hi < v.lo || k.lo > v.hi);
    Ok(KrawczykResult { image, strict_interior: strict, excluded, contraction_upper: norm })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::certificates::{parse_q, q_int};

    #[test]
    fn isolates_the_real_root_of_cubic() {
        let mut f = Poly::zero();
        f.add_term(vec![3], q_int(1));
        f.add_term(vec![1], q_int(-2));
        f.add_term(vec![0], q_int(-5));
        let b = [(parse_q("209455/100000").unwrap(), parse_q("209456/100000").unwrap())];
        let r = krawczyk(&[f.clone()], &b).unwrap();
        assert!(r.strict_interior && r.contraction_upper < 1.0);
        let off = [(q_int(3), q_int(4))];
        assert!(!krawczyk(&[f], &off).unwrap().strict_interior);
    }
}
