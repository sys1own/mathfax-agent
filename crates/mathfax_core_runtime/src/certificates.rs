//! Shared exact-rational data types: rationals in "p/q" form and sparse multivariate polynomials.

use num_bigint::BigInt;
use num_rational::BigRational;
use num_traits::{One, Signed, Zero};
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::str::FromStr;

pub type Q = BigRational;

pub fn parse_q(s: &str) -> Result<Q, String> {
    let (num, den) = match s.split_once('/') {
        Some((n, d)) => (n, d),
        None => (s, "1"),
    };
    let n = BigInt::from_str(num.trim()).map_err(|e| format!("bad rational '{s}': {e}"))?;
    let d = BigInt::from_str(den.trim()).map_err(|e| format!("bad rational '{s}': {e}"))?;
    if d.is_zero() {
        return Err(format!("zero denominator in '{s}'"));
    }
    Ok(Q::new(n, d))
}

pub fn fmt_q(q: &Q) -> String {
    if q.denom().is_one() {
        q.numer().to_string()
    } else {
        format!("{}/{}", q.numer(), q.denom())
    }
}

pub fn q_int(i: i64) -> Q {
    Q::from_integer(BigInt::from(i))
}

pub type Monomial = Vec<u32>;

/// Sparse polynomial with exact rational coefficients; zero coefficients are never stored.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Poly {
    pub terms: BTreeMap<Monomial, Q>,
}

impl Poly {
    pub fn zero() -> Self {
        Poly::default()
    }

    pub fn monomial(m: Monomial, c: Q) -> Self {
        let mut p = Poly::zero();
        p.add_term(m, c);
        p
    }

    pub fn add_term(&mut self, m: Monomial, c: Q) {
        if c.is_zero() {
            return;
        }
        let entry = self.terms.entry(m.clone()).or_insert_with(Q::zero);
        *entry += c;
        if entry.is_zero() {
            self.terms.remove(&m);
        }
    }

    pub fn add_scaled(&mut self, other: &Poly, c: &Q) {
        for (m, v) in &other.terms {
            self.add_term(m.clone(), v * c);
        }
    }

    pub fn mul(&self, other: &Poly) -> Poly {
        let mut out = Poly::zero();
        for (ma, ca) in &self.terms {
            for (mb, cb) in &other.terms {
                let m: Monomial = ma.iter().zip(mb).map(|(a, b)| a + b).collect();
                out.add_term(m, ca * cb);
            }
        }
        out
    }

    pub fn degree(&self) -> u32 {
        self.terms.keys().map(|m| m.iter().sum()).max().unwrap_or(0)
    }

    pub fn eval(&self, point: &[Q]) -> Q {
        let mut total = Q::zero();
        for (m, c) in &self.terms {
            let mut v = c.clone();
            for (i, e) in m.iter().enumerate() {
                for _ in 0..*e {
                    v *= &point[i];
                }
            }
            total += v;
        }
        total
    }

    pub fn from_json(value: &Value, nvars: usize) -> Result<Poly, String> {
        let arr = value.as_array().ok_or("polynomial must be a list of [exponents, coeff]")?;
        let mut p = Poly::zero();
        for term in arr {
            let pair = term.as_array().filter(|a| a.len() == 2).ok_or("bad polynomial term")?;
            let exps = pair[0].as_array().ok_or("bad exponent vector")?;
            if exps.len() != nvars {
                return Err(format!("exponent vector length {} != {nvars}", exps.len()));
            }
            let m: Monomial = exps
                .iter()
                .map(|e| e.as_u64().filter(|v| *v <= 64).map(|v| v as u32).ok_or("bad exponent"))
                .collect::<Result<_, _>>()?;
            let c = parse_q(pair[1].as_str().ok_or("coefficient must be a string")?)?;
            p.add_term(m, c);
        }
        Ok(p)
    }

    pub fn to_json(&self) -> Value {
        Value::Array(self.terms.iter().map(|(m, c)| json!([m, fmt_q(c)])).collect())
    }
}

/// All monomials in `nvars` variables of total degree at most `deg`, in graded order.
pub fn monomials(nvars: usize, deg: u32) -> Vec<Monomial> {
    let mut out = Vec::new();
    for d in 0..=deg {
        fill(nvars, d, 0, &mut vec![0; nvars], &mut out);
    }
    out
}

fn fill(nvars: usize, left: u32, idx: usize, cur: &mut Monomial, out: &mut Vec<Monomial>) {
    if nvars == 0 {
        if left == 0 {
            out.push(cur.clone());
        }
        return;
    }
    if idx == nvars - 1 {
        cur[idx] = left;
        out.push(cur.clone());
        cur[idx] = 0;
        return;
    }
    for e in (0..=left).rev() {
        cur[idx] = e;
        fill(nvars, left - e, idx + 1, cur, out);
        cur[idx] = 0;
    }
}

/// Reduced row echelon form; returns the pivot column of each leading row.
pub fn rref(m: &mut [Vec<Q>], ncols: usize) -> Vec<usize> {
    let mut pivots = Vec::new();
    let mut row = 0;
    for col in 0..ncols {
        if row >= m.len() {
            break;
        }
        let Some(p) = (row..m.len()).find(|&r| !m[r][col].is_zero()) else { continue };
        m.swap(row, p);
        let inv = Q::one() / &m[row][col];
        for v in m[row].iter_mut() {
            if !v.is_zero() {
                *v *= &inv;
            }
        }
        let pivot_row = m[row].clone();
        for (r, other) in m.iter_mut().enumerate() {
            if r != row && !other[col].is_zero() {
                let factor = other[col].clone();
                for (v, p) in other.iter_mut().zip(&pivot_row) {
                    if !p.is_zero() {
                        *v -= &factor * p;
                    }
                }
            }
        }
        pivots.push(col);
        row += 1;
    }
    pivots
}

/// One solution of A x = b (free variables set to zero), or None if inconsistent.
pub fn solve_linear(a: &[Vec<Q>], b: &[Q], ncols: usize) -> Option<Vec<Q>> {
    let mut aug: Vec<Vec<Q>> = a
        .iter()
        .zip(b)
        .map(|(row, rhs)| {
            let mut r = row.clone();
            r.push(rhs.clone());
            r
        })
        .collect();
    let pivots = rref(&mut aug, ncols + 1);
    if pivots.contains(&ncols) {
        return None;
    }
    let mut x = vec![Q::zero(); ncols];
    for (r, &col) in pivots.iter().enumerate() {
        x[col] = aug[r][ncols].clone();
    }
    Some(x)
}

/// Basis of the null space {v : A v = 0}.
pub fn nullspace(a: &[Vec<Q>], ncols: usize) -> Vec<Vec<Q>> {
    let mut m = a.to_vec();
    let pivots = rref(&mut m, ncols);
    let free: Vec<usize> = (0..ncols).filter(|c| !pivots.contains(c)).collect();
    free.iter()
        .map(|&f| {
            let mut v = vec![Q::zero(); ncols];
            v[f] = Q::one();
            for (r, &p) in pivots.iter().enumerate() {
                v[p] = -m[r][f].clone();
            }
            v
        })
        .collect()
}

/// Exact LDL^T of a symmetric matrix. Returns (L, D) only if the matrix is positive semidefinite.
pub fn ldlt_psd(s: &[Vec<Q>]) -> Option<(Vec<Vec<Q>>, Vec<Q>)> {
    let n = s.len();
    let mut a = s.to_vec();
    let mut l = vec![vec![Q::zero(); n]; n];
    let mut d = vec![Q::zero(); n];
    for k in 0..n {
        let pivot = a[k][k].clone();
        if pivot.is_negative() {
            return None;
        }
        l[k][k] = Q::one();
        if pivot.is_zero() {
            // A zero pivot is admissible only if the whole remaining column vanishes.
            if (k + 1..n).any(|i| !a[i][k].is_zero()) {
                return None;
            }
            continue;
        }
        d[k] = pivot.clone();
        for i in k + 1..n {
            l[i][k] = &a[i][k] / &pivot;
        }
        for i in k + 1..n {
            for j in k + 1..n {
                let delta = &l[i][k] * &pivot * &l[j][k];
                a[i][j] -= delta;
            }
        }
    }
    Some((l, d))
}
