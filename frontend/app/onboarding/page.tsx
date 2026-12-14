'use client'

import { useState } from 'react'
import { useRouter } from 'next/navigation'
import { Globe2, Users, AlarmClock, Map, Target } from 'lucide-react'
import { supabase } from '../../lib/supabase'

const JARVIS_URL = process.env.NEXT_PUBLIC_JARVIS_URL || 'http://localhost:8000'

type Step = 'name' | 'tour'

const slides = [
  {
    icon: Globe2,
    title: 'Always aware of your world',
    description: "JARVIS knows your location, weather, and time. Ask anything — should I carry an umbrella? What's the temperature? Is it a good time to leave?",
    example: '"What\'s the weather like right now?"'
  },
  {
    icon: Users,
    title: 'Remembers your people',
    description: 'Add anyone important to you. JARVIS remembers their details, birthdays, and your history together.',
    example: '"Add Dalia to my people. She\'s my sister and a physiotherapist."'
  },
  {
    icon: AlarmClock,
    title: 'Reminders and timers',
    description: 'Set reminders for specific times or countdown timers for anything. JARVIS will alert you when it\'s time.',
    example: '"Remind me to call mum at noon. Set a 10 minute timer."'
  },
  {
    icon: Map,
    title: 'Find places and directions',
    description: 'Find restaurants, churches, ATMs, pharmacies near you. Get real traffic-aware directions to anywhere.',
    example: '"Find a restaurant near me. How long to get to work?"'
  },
  {
    icon: Target,
    title: 'Goals and daily planning',
    description: 'Track your goals and let JARVIS proactively remind you. Every morning you get a briefing with what matters today.',
    example: '"Add getting a remote job as a goal. What are my priorities today?"'
  },
]

export default function OnboardingPage() {
  const router = useRouter()
  const [step, setStep] = useState<Step>('name')
  const [name, setName] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [currentSlide, setCurrentSlide] = useState(0)

  const handleSubmit = async () => {
    if (!name.trim()) {
      setError('Please enter your name')
      return
    }
    setLoading(true)
    setError('')
    try {
      const { data: { session } } = await supabase.auth.getSession()
      if (!session) throw new Error('Not authenticated')

      const res = await fetch(`${JARVIS_URL}/users/profile`, {
        method: 'PATCH',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${session.access_token}`,
        },
        body: JSON.stringify({ display_name: name.trim() }),
      })
      if (!res.ok) throw new Error('Failed to save')
      setStep('tour')
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Something went wrong')
      setLoading(false)
    }
  }

  if (step === 'tour') {
    return (
      <div className="min-h-screen flex flex-col items-center justify-center bg-jarvis-bg px-6">

        {/* Header */}
        <div className="w-full max-w-sm mb-8 flex items-center justify-between">
          <h2 className="text-white font-semibold">Here&apos;s what JARVIS can do</h2>
          <button
            onClick={() => router.push('/')}
            className="text-jarvis-muted text-sm hover:text-jarvis-text transition-colors"
          >
            Skip
          </button>
        </div>

        {/* Slide card */}
        <div className="w-full max-w-sm bg-jarvis-surface rounded-2xl p-8 border border-jarvis-border">
          <div className="mb-6 flex justify-center text-jarvis-link">{(() => { const Icon = slides[currentSlide].icon; return <Icon size={48} strokeWidth={1.5} aria-hidden="true" /> })()}</div>
          <h3 className="text-white text-lg font-semibold mb-3 text-center">
            {slides[currentSlide].title}
          </h3>
          <p className="text-jarvis-muted text-sm text-center leading-relaxed mb-6">
            {slides[currentSlide].description}
          </p>
          <div className="bg-jarvis-raised rounded-xl px-4 py-3 border border-jarvis-border">
            <p className="text-jarvis-link text-xs text-center italic">
              {slides[currentSlide].example}
            </p>
          </div>
        </div>

        {/* Dot indicators */}
        <div className="flex gap-2 mt-6 mb-8">
          {slides.map((_, i) => (
            <button
              key={i}
              onClick={() => setCurrentSlide(i)}
              className={`h-2 rounded-full transition-all ${
                i === currentSlide ? 'bg-jarvis-accent w-4' : 'bg-jarvis-border w-2'
              }`}
            />
          ))}
        </div>

        {/* Navigation */}
        <div className="w-full max-w-sm flex gap-3">
          {currentSlide > 0 && (
            <button
              onClick={() => setCurrentSlide(prev => prev - 1)}
              className="flex-1 py-3 rounded-xl border border-jarvis-border
                         text-jarvis-muted text-sm hover:border-jarvis-border-strong transition-colors"
            >
              Back
            </button>
          )}
          <button
            onClick={() => {
              if (currentSlide < slides.length - 1) {
                setCurrentSlide(prev => prev + 1)
              } else {
                router.push('/')
              }
            }}
            className="flex-1 py-3 rounded-xl bg-jarvis-accent hover:bg-jarvis-accent-dim
                       text-white text-sm font-medium transition-colors"
          >
            {currentSlide < slides.length - 1 ? 'Next →' : 'Start chatting →'}
          </button>
        </div>

        {/* Progress */}
        <p className="text-jarvis-muted text-xs mt-4">{currentSlide + 1} of {slides.length}</p>

      </div>
    )
  }

  return (
    <div className="min-h-screen flex items-center justify-center bg-jarvis-bg">
      <div className="w-full max-w-sm px-6">

        <div className="text-center mb-8">
          <h1 className="text-title font-semibold text-white mb-2">Welcome to JARVIS</h1>
          <p className="text-jarvis-muted text-sm">Your personal AI. Let&apos;s start with your name.</p>
        </div>

        <div className="space-y-4">
          <div>
            <label className="text-sm text-jarvis-muted mb-2 block">
              What should JARVIS call you?
            </label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && handleSubmit()}
              placeholder="Your first name"
              autoFocus
              className="w-full px-4 py-3 rounded-xl bg-jarvis-raised border border-jarvis-border
                         text-white placeholder:text-jarvis-muted text-base
                         focus:outline-none focus:border-jarvis-accent transition-colors"
            />
            {error && <p className="text-jarvis-danger text-xs mt-2">{error}</p>}
          </div>

          <button
            onClick={handleSubmit}
            disabled={loading || !name.trim()}
            className="w-full py-3 rounded-xl font-medium text-base transition-all
                       bg-jarvis-accent hover:bg-jarvis-accent-dim text-white
                       disabled:opacity-40 disabled:cursor-not-allowed"
          >
            {loading ? 'Saving...' : "Let's go →"}
          </button>
        </div>

        <p className="text-center text-xs text-jarvis-muted mt-6">
          You can change this anytime in settings.
        </p>
      </div>
    </div>
  )
}
