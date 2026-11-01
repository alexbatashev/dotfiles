# Coding styles and idioms

## 1.1 Borrowing over cloning

Prefer `&T`, `&[T]`, and `&str` when ownership is unnecessary. Avoid large clones, clone late in iterator chains with `.cloned()` or `.copied()`, and adjust API lifetimes where useful.

Clone for independent mutable copies, shared `Arc`/`Rc` handles, cached results, or APIs requiring owned data. A clone can be preferable to a large refactor outside performance-critical code.

```rust
fn get_config(&self) -> Config {
  self.cached_config.clone()
}
```

If a function needs ownership, accept an owned argument rather than cloning a borrow:

```rust
fn take_a_borrow(thing: &Thing) {
  let thing_cloned = thing.clone(); // the caller should have passed ownership instead
}
```

Prefer borrowing:

```rust
fn process(name: &str) {
  println!("Hello {name}");
}

let user = String::from("foo");
process(&user);
```

Avoid redundant cloning:

```rust
fn process_string(name: String) {
  println!("Hello {name}");
}

let user = String::from("foo");
process(user.clone()); // Unnecessary clone
```

## 1.2 Passing `Copy` types by value

Pass small, cheap `Copy` types by value:

```rust
fn increment(x: u32) -> u32 {
    x + 1
}

let num = 1;
let new_num = increment(num); // `num` still usable after this point
```

Derive `Copy` for small plain-data structs and enums whose fields all implement `Copy`. Aim for two or three machine words, up to 24 bytes on a 64-bit system. Account for the largest enum variant. Owning `Vec` or `String` fields prevents `Copy`.

Arrays of `Copy` elements are copyable, but large stack allocations can overflow. Keep `Copy` and `Iterator` on separate types, as explained in [§1.5](#15-iterator-iter-vs-for).

Primitive sizes in bytes: `i8/u8/bool` 1, `i16/u16` 2, `i32/u32/f32/char` 4, `i64/u64/f64` 8, `i128/u128` 16. `isize/usize` depend on the architecture.

Can derive `Copy`:

```rust
#[derive(Debug, Copy, Clone)]
struct Point {
  x: f32,
  y: f32,
  z: f32
}
```

Cannot derive `Copy`:

```rust
#[derive(Debug, Clone)]
struct BadIdea {
  age: i32,
  name: String, // String is not `Copy`
}
```

A simple enum:

```rust
#[derive(Debug, Copy, Clone)]
enum Direction {
  North,
  South,
  East,
  West,
}
```

## 1.3 Handling `Option<T>` and `Result<T, E>`

Use `match` for multiple variants, guards, or complex transformations:

```rust
match self {
  Ok(Direction::South) => { … },
  Ok(Direction::North) => { … },
  Ok(Direction::East) => { … },
  Ok(Direction::West) => { … },
  Err(E::One) => { … },
  Err(E::Two) => { … },
}

match self {
  Some(3|5) => { … }
  Some(x) if x > 10  => { … }
  Some(x) => { … }
  None => { … }
}
```

```rust
match self {
  Ok(t) => Ok(Some(t)),
  Err(E::Empty) => Ok(None),
  Err(err) => Err(err),
}
```

Use `let...else` when an unmatched value should return, break, or continue without inspecting that value:

```rust
let Some(&Direction::North) = self.direction.as_ref() else {
	return Err(DirectionNotAvailable(self.direction));
}
```

```rust
for x in self {
    let Some(x) = x else {
	continue;
    }
}
```

Use `if let...else` when the fallback needs computation:

```rust
if let Some(x) = self.next() {
  // computation
} else {
  // computation when `None/Err` or not matched
}
```

Propagate unhandled errors with `?`. Prefer `.ok()`, `.ok_or()`, or `.ok_or_else()` to manual conversions such as:

```rust
match self {
  Ok(t) => Some(t),
  Err(_) => None
}
```

Prefer `let...else` when a precomputed fallback can return early, rather than nesting the normal path:

```rust
if let Some(values) = self.next() {
  // computation
  (Some(..), values)
} else {
  (None, Vec::new())
}
```

Avoid `unwrap` and `expect` outside tests:

```rust
let port = config.port.unwrap();
```

## 1.4 Avoid eager allocation

Use `_else` variants of `or`, `map_or`, `unwrap_or`, and `ok_or` for allocating or stateful fallbacks. Their closures run only when needed. Use `unwrap_or_default` for default values.

Prefer:

```rust
let x = None;
assert_eq!(x.ok_or(ParseError::ValueAbsent), Err(ParseError::ValueAbsent));

let x = None;
assert_eq!(x.ok_or_else(|| ParseError::ValueAbsent(format!("this is a value {x}"))), Err(ParseError::ValueAbsent));


let x: Result<_, &str> = Ok("foo");
assert_eq!(x.map_or(42, |v| v.len()), 3);


let x : Result<_, String> = Ok("foo");
assert_eq!(x.map_or_else(|e|format!("Error: {e}"), |v| v.len()), 3);

let x = "1,2,3,4";
assert_eq!(x.parse_to_option_vec.unwrap_or_else(Vec::new), Ok(vec![1, 2, 3, 4]));
```

Avoid eager fallbacks:

```rust
let x : Result<_, String> = Ok("foo");
assert_eq!(x.map_or(format!("Error with uninformed content"), |v| v.len()), 3);

let x = "1,2,3,4";
assert_eq!(x.parse_to_option_vec.unwrap_or(Vec::new()), Ok(vec![1, 2, 3, 4])); // could be replaced with `.unwrap_or_default`

let x = None;
assert_eq!(x.ok_or(ParseError::ValueAbsent(format!("this is a value {x}"))), Err(ParseError::ValueAbsent));
```

Log with `inspect_err` and convert errors with `map_err`:

```rust
let x = Err(ParseError::InvalidContent(...));

x
.inspect_err(|err| tracing::error!("function_name: {err}"))
.map_err(|err| GeneralError::from(("function_name", err)))?;
```

## 1.5 Iterator, `.iter` vs `for`

Both forms sum the even numbers from 0 through 10 after adding one to each:

```rust
let mut sum = 0;
for x in 0..=10 {
    if x % 2 == 0 {
        sum += x + 1;
    }
}
```

```rust
let sum: i32 = (0..=10)
    .filter(|x| x % 2 == 0)
    .map(|x| x + 1)
    .sum();
```

Use `for` for early exits, side effects, or clearer control flow:

```rust
for value in &mut value {
    if *value == 0 {
        break;
    }
    *value += fancy_equation();
}
```

Use iterator chains for transformations, indices, windows, chunks, or combining sources without intermediate collections:

```rust
let values: Vec<_> = vec.into_iter()
    .enumerate()
    .filter(|(_index, value)| value % 2 == 0)
    .map(|(index, value)| value % index)
    .collect()
```

Iterators also work in `for` loops:

```rust
for value in vec.iter().enumerate()
    .filter(|(index, value)| value % index == 0) {
    // ...
}
    
```

* Adapters such as `.map()` and `.filter()` are lazy. Consumers such as `.collect()`, `.sum()`, or `.for_each()` drive them. The compiler can combine a chain into one loop.
* Use `rustfmt` for long chains. Replace unreadable chains with loops.
* Avoid unnecessary intermediate collections. Prefer `.iter()` when retaining the collection or iterating over `Copy` elements.
* Keep `Copy` and `Iterator` separate. Advancing a copied iterator leaves the original unchanged. Implement `IntoIterator` on the `Copy` type and return a separate iterator, as the newer `core::range` types do.
* Prefer `.sum()` to `.fold()` for sums. Add any initial value to the result.

## 1.6 Comments that explain constraints

Use names and types to explain behavior. Comment on non-obvious safety requirements, performance constraints, external requirements, and tradeoffs:

```rust
// SAFETY: We have checked that the pointer is valid and non-null. @Function xyz.
unsafe { std::ptr::copy_nonoverlapping(src, dst, len); }
```

```rust
// This algorithm is a fast square root approximation
const THREE_HALVES: f32 = 1.5;
fn q_rsqrt(number: f32 ) -> f32 {
	let mut i: i32 = number.to_bits() as i32;
i = 0x5F375A86_i32.wrapping_sub(i >> 1);
let y = f32::from_bits(i as u32);
y * (THREE_HALVES - (number * 0.5 * y * y))
}
```

Link to the rationale when needed:

```rust
// PERF: Generating the root store per subgraph caused high TLS startup latency on MacOS
// This works as a caching alternative. See: [ADR-123](link/to/adr-123)
let subgraph_tls_root_store: RootCertStore = configuration
    .tls
    .subgraph
    .all
    .create_certificate_store()
    .transpose()?
    .unwrap_or_else(crate::services::http::HttpClientService::native_roots_store);
let connector_tls_root_store: RootCertStore = configuration
    .tls
    .connector
    .all
    .create_certificate_store()
    .transpose()?
    .unwrap_or_else(crate::services::http::HttpClientService::native_roots_store);
```

Remove long or obvious comments such as:

```rust
// Lorem Ipsum is simply dummy text of the printing and typesetting industry. 
// Lorem Ipsum has been the industry's standard dummy text ever since the 1500s, 
// when an unknown printer took a galley
fn do_something_odd() {
  …
}
```

```rust
fn computation() {
  // increment i by 1
  i += 1;
}
```

### Breaking up long functions over commenting them

Replace step-by-step commentary with named functions when their names clarify the flow and their behavior warrants separate tests.

Instead of:

```rust
fn process_request(request: T) {
    // We first need to validate request, because of corner case x, y, z
    // As the payload can only be decoded when they are valid
    // Then we can perform authorization on the payload
    // lastly with the authorized payload we can dispatch to handler
}
```

Prefer:

```rust
fn process_request(request: T) -> Result<(), Error> {
    validate_request_headers(&request)?;
    let payload = decode_payload(&request);
    authorize(&payload)?;
    dispatch_to_handler(payload)
}

#[cfg(test)]
mod tests {
    #[test]
    fn validate_request_happy_path() { ... }

    #[test]
    fn validate_request_fails_on_x() { ... }

    #[test]
    fn validate_request_fails_on_y() { ... }

    #[test]
    fn decode_validated_request() { ... }

    #[test]
    fn authorize_payload_xyz() { ... }
}
```

Check [§1.8](#18-when-to-extract-a-function-and-when-not-to) before extracting duplicated lines. Fix or remove stale comments. Use design documents or architecture decision records for longer rationale, and Rust documentation comments for usage and runnable examples.

## 1.7 Import declarations

Group imports as `std/core/alloc`, external dependencies, workspace crates, `super::`, then `crate::`. See the [rustfmt discussion](https://github.com/rust-lang/rustfmt/issues/4107).

```rust
// std
use std::sync::Arc;

// external crates
use chrono::Utc;
use juniper::{FieldError, FieldResult};
use uuid::Uuid;

// crate code lives in workspace
use broker::database::PooledConnection;

// super:: / crate::
use super::schema::{Context, Payload};
use super::update::convert_publish_payload;
use crate::models::Event;
```

Some organizations put their own external crates immediately after `std`:

```rust
// std
use std::sync::Arc;

// enterprise external crates
use enterprise_crate_name::some_module::SomeThing;

// external crates
use chrono::Utc;
use juniper::{FieldError, FieldResult};
use uuid::Uuid;

// crate code lives in workspace
use broker::database::PooledConnection;

// super:: / crate::
use super::schema::{Context, Payload};
use super::update::convert_publish_payload;
use crate::models::Event;
```

Configure `rustfmt.toml`:

```toml
reorder_imports = true
imports_granularity = "Crate"
group_imports = "StdExternalCrate"
```

## 1.8 When to extract a function and when not to

* Extract shared decisions used in at least three places. The [rule of three](https://martinfowler.com/books/refactoring.html), attributed to Don Roberts, recommends tolerating two short copies before refactoring.
* Extract when a name clarifies intent, the behavior warrants isolated tests, or a small signature hides complex logic.
* Avoid extraction solely for line count, speculative callers, or similar-looking code that requires flags or extra branches to combine. A single-caller helper should clarify intent.
* [DRY](https://en.wikipedia.org/wiki/Don%27t_repeat_yourself) concerns shared knowledge. Keep independent decisions separate even when their code looks alike.

Leave independent formatting decisions inline:

```rust
// Similar-looking lines, but the `.env` and `.toml` formats are
// unrelated decisions that will evolve independently:
writeln!(env_file, "{key}={value}")?;
// ... elsewhere ...
writeln!(toml_file, "{key} = \"{value}\"")?;
```

This helper couples them through a flag:

```rust
// One helper, two behaviors, and a `bool` to pick between them:
fn write_entry(out: &mut impl Write, key: &str, value: &str, quoted: bool) -> io::Result<()> {
    if quoted {
        writeln!(out, "{key} = \"{value}\"")
    } else {
        writeln!(out, "{key}={value}")
    }
}
```

`write_entry(out, key, value, true)` hides the flag's meaning. See [flag arguments](https://martinfowler.com/bliki/FlagArgument.html). An enum such as `Quoting::Quoted` clarifies a warranted mode selector, but does not justify combining independent decisions. Clippy's [`fn_params_excessive_bools`](https://rust-lang.github.io/rust-clippy/master/index.html#fn_params_excessive_bools) flags excessive boolean parameters.

Extract shared knowledge:

```rust
// The definition of "retryable" is ONE business decision used in many
// places. If it changes, it must change everywhere at once:
fn is_retryable(status: StatusCode) -> bool {
    status == StatusCode::TOO_MANY_REQUESTS || status.is_server_error()
}
```

To remove a wrong abstraction, [inline each call, substitute its arguments, remove dead branches, then reassess what remains shared](https://sandimetz.com/blog/2016/1/20/the-wrong-abstraction). Ask coding agents to simplify this way before extending the helper. Prefer duplication when the shared decision is unclear.

### Keep tests readable

Keep setup, action, and assertion visible together. Share fixtures and setup where useful, but keep actions and assertions inline. Untested helper logic can weaken every dependent test, and shared helpers can couple unrelated tests. See [DAMP](https://testing.googleblog.com/2019/12/testing-on-toilet-tests-too-dry-make.html) and [Software Engineering at Google, chapter 12](https://abseil.io/resources/swe-book/html/ch12.html).
