/** Sorted port numbers with each run of three or more consecutive ones as a range, said
 * "19140 to 19149" (a screen reader reads a dash as minus; review). */
export function runs(nums: number[]): string {
  const out: string[] = [];
  for (let i = 0; i < nums.length; ) {
    let j = i;
    while (j + 1 < nums.length && nums[j + 1] === nums[j] + 1) j++;
    if (j - i >= 2) out.push(`${nums[i]} to ${nums[j]}`);
    else out.push(...nums.slice(i, j + 1).map(String));
    i = j + 1;
  }
  return out.join(", ");
}
