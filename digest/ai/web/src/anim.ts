// Central GSAP setup for Arthur.OS.
//
// All GSAP-driven motion in the portal flows through this module so the
// useGSAP plugin is registered exactly once and components share a single
// motion vocabulary (easing + durations). Continuous micro-loops
// (spin / pulse / marquee / blink) stay in CSS — GSAP only owns the
// entrance, transition, and value animations.
import gsap from 'gsap'
import { ScrollTrigger } from 'gsap/ScrollTrigger'
import { useGSAP } from '@gsap/react'

gsap.registerPlugin(useGSAP, ScrollTrigger)

// Shared motion tokens — keep entrances crisp and consistent.
export const EASE = 'power3.out'
export const EASE_IN = 'power2.in'
export const DUR = 0.5
export const STAGGER = 0.05

export { gsap, useGSAP, ScrollTrigger }
