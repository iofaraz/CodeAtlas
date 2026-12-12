import type { SearchQuestion } from "@/types/search";

// MOCK DATA ONLY — illustrative, not dataset statistics.
const q = (
  id: number, title: string, excerpt: string, tags: string[],
  votes: number, views: number, createdAt: string, hasAcceptedAnswer: boolean,
): SearchQuestion => ({ id: String(id), title, excerpt, tags, votes, views, createdAt, hasAcceptedAnswer });

export const MOCK_QUESTIONS: SearchQuestion[] = [
  q(1, "How does binary search work on a sorted array?", "I understand the idea of halving the search range each step, but I am unsure how to handle the boundaries when the target is missing from the sorted array.", ["binary-search", "arrays", "algorithms", "sorting"], 42, 12400, "2019-03-14", true),
  q(2, "Why is binary search O(log n) and not O(n)?", "I keep reading that binary search runs in logarithmic time on a sorted array. How do I prove this formally using a recurrence relation?", ["time-complexity", "binary-search", "recurrence-relation"], 31, 8700, "2018-09-02", true),
  q(3, "Binary search on a rotated sorted array", "Given a sorted array that has been rotated at an unknown pivot, how can I modify binary search to find an element in O(log n) time?", ["binary-search", "arrays", "algorithms"], 27, 5200, "2020-01-21", true),
  q(4, "Difference between binary search and a binary search tree", "Are binary search and a binary search tree the same idea? When would I prefer a sorted array with binary search over a balanced tree?", ["data-structures", "binary-trees", "search-algorithms"], 19, 9800, "2017-06-05", true),
  q(5, "Binary search with duplicates: finding the first occurrence", "Standard binary search returns any matching index. What small change guarantees the leftmost position when the sorted array contains duplicates?", ["binary-search", "arrays"], 14, 3100, "2021-11-30", false),
  q(6, "Is binary search possible on a linked list?", "Random access is required for the usual implementation. Can binary search be adapted to a sorted linked list, and what does it cost?", ["linked-lists", "binary-search", "time-complexity"], 8, 2400, "2016-04-12", false),
  q(7, "What is the difference between a stack and a queue?", "Both store a collection of elements, but I am confused about when to use a stack versus a queue. Which real problems map naturally to each?", ["data-structures", "stack", "queue"], 56, 21300, "2017-02-18", true),
  q(8, "Implementing a queue using two stacks: what is the amortized cost?", "I know a queue can be built from two stacks. Why is dequeue amortized O(1) even though a single dequeue can take O(n)?", ["data-structures", "stack", "queue", "amortized-analysis"], 38, 14100, "2018-05-23", true),
  q(9, "Time complexity of nested loops with dependent bounds", "For i from 1 to n and j from 1 to i, how do I count the total iterations and express the time complexity of these nested loops?", ["time-complexity", "loops", "algorithms"], 33, 11800, "2019-08-09", true),
  q(10, "Time complexity of nested loops when the inner variable doubles", "The inner loop runs j *= 2 while the outer loop runs n times. Is the total for these nested loops O(n log n)?", ["time-complexity", "loops", "logarithms"], 22, 7600, "2020-10-03", true),
  q(11, "SQL joins: INNER vs LEFT vs FULL OUTER", "I can write basic queries but mix up how SQL joins treat unmatched rows. Can someone explain each join type with a small example?", ["sql", "databases", "joins"], 74, 38900, "2016-09-27", true),
  q(12, "When is a self join useful in SQL?", "I have seen a table joined to itself for employee and manager lookups. What other problems are solved with a self join?", ["sql", "databases", "joins"], 17, 6400, "2019-12-11", true),
  q(13, "Why does my SQL join return duplicate rows?", "Joining orders to customers returns each order several times. How do I find which join condition is producing the duplicates?", ["sql", "joins", "databases", "debugging"], 12, 9100, "2021-03-02", false),
  q(14, "What is database normalization and when should I stop?", "Textbooks describe normal forms up to BCNF and beyond. In practice, when does further normalization stop paying off?", ["databases", "normalization", "schema-design"], 29, 10700, "2018-01-15", true),
  q(15, "What is the difference between a process and a thread?", "Both seem to represent running code. What resources does each own, and why are threads considered lighter to create?", ["operating-systems", "processes", "threads", "concurrency"], 61, 27400, "2017-07-04", true),
  q(16, "What causes a deadlock and how can it be prevented?", "I have read about the four necessary conditions. Which one is easiest to break in a real system, and what does that cost?", ["operating-systems", "deadlock", "concurrency"], 45, 16800, "2018-11-19", true),
  q(17, "How does virtual memory use page tables?", "I understand that virtual addresses are translated, but how do multi-level page tables and the TLB fit together?", ["operating-systems", "virtual-memory", "paging"], 24, 8300, "2020-04-28", true),
  q(18, "What happens during the TCP three-way handshake?", "Which flags and sequence numbers are exchanged in each step, and what goes wrong if the final ACK is lost?", ["computer-networks", "tcp", "protocols"], 52, 19600, "2017-10-09", true),
  q(19, "TCP vs UDP: when should I use each?", "I know TCP is reliable and UDP is not. Which applications actually prefer UDP, and how do they handle lost packets?", ["computer-networks", "tcp", "udp"], 36, 13200, "2019-05-30", true),
  q(20, "How does DNS resolution work step by step?", "Between the browser, the resolver, root servers and authoritative servers, where does caching happen?", ["computer-networks", "dns", "protocols"], 21, 7100, "2021-06-14", false),
  q(21, "Quicksort worst case and how to avoid it", "Quicksort degrades to O(n^2) on already sorted input with a naive pivot. Which pivot strategies avoid this?", ["algorithms", "sorting", "quicksort", "time-complexity"], 40, 15900, "2018-03-07", true),
  q(22, "Merge sort vs quicksort: which is faster in practice?", "Both average O(n log n). Why is quicksort often faster on arrays while merge sort is preferred for linked lists?", ["algorithms", "sorting", "merge-sort", "quicksort"], 35, 12900, "2019-10-22", true),
  q(23, "Why can Dijkstra's algorithm not handle negative edges?", "What exactly breaks in the correctness proof when an edge weight is negative, and when should I use Bellman-Ford?", ["algorithms", "graphs", "shortest-path"], 28, 9500, "2020-07-16", true),
  q(24, "Hash table collision resolution: chaining vs open addressing", "How do the two approaches compare for cache behavior, deletion and load factor limits?", ["data-structures", "hash-tables"], 26, 8800, "2018-08-25", true),
  q(25, "Recursion vs iteration: is one more efficient?", "Converting a recursive function to a loop sometimes saves stack space. Does it ever change the asymptotic running time?", ["programming", "recursion", "time-complexity"], 15, 5600, "2021-01-08", false),
  q(26, "Why does appending to a Python list run in amortized O(1)?", "Resizing copies every element, yet append is described as constant time. How does over-allocation make that true?", ["programming", "python", "amortized-analysis", "arrays"], 23, 7900, "2020-02-12", true),
  q(27, "Pass by value vs pass by reference in Java", "Java is described as always pass by value, but modifying an object inside a method changes it for the caller. Why?", ["programming", "java", "memory"], 48, 22700, "2017-12-01", true),
  q(28, "What is a B-tree and why do databases use it?", "How does a high branching factor reduce disk reads compared to a binary tree when indexing large tables?", ["data-structures", "databases", "b-trees", "indexing"], 32, 10300, "2019-02-26", true),
  q(29, "How do I detect a cycle in a linked list?", "Besides storing visited nodes, is there a constant-space approach, and why does Floyd's tortoise and hare work?", ["data-structures", "linked-lists", "algorithms"], 37, 14600, "2018-06-13", true),
  q(30, "Difference between BFS and DFS and when to use each", "Both traverse a graph in O(V + E). Which problems favor breadth-first and which favor depth-first search?", ["algorithms", "graphs", "bfs", "dfs"], 44, 17400, "2019-09-03", true),
];

/** Phrases offered by the autocomplete dropdown (mock stand-in for a Trie endpoint). */
export const SUGGESTION_PHRASES: string[] = [
  "binary search", "binary search tree", "binary search time complexity",
  "binary search on a sorted array", "binary search vs linear search",
  "stack vs queue", "time complexity of nested loops", "SQL joins",
  "TCP three-way handshake", "TCP vs UDP", "deadlock prevention", "quicksort worst case",
  "merge sort vs quicksort", "hash table collisions", "Dijkstra negative edges",
  "virtual memory paging", "process vs thread", "database normalization",
  "BFS vs DFS", "linked list cycle detection",
];

/** Example searches shown on the landing page. */
export const EXAMPLE_SEARCHES = ["stack vs queue", "time complexity of nested loops", "SQL joins"];
