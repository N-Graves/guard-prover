export function clamp(x) {
  if (x < 0) return 0; // guarded
  return x;
}

export function double(x) {
  return x * 2; // decorative
}
