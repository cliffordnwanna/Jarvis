'use client'

import { useEffect } from 'react'
import { useRouter } from 'next/navigation'
import { Auth } from '@supabase/auth-ui-react'
import { ThemeSupa } from '@supabase/auth-ui-shared'
import { supabase } from '../../lib/supabase'

// The Supabase Auth UI mounts after hydration and used to push the card down (layout shift 0.143 on mobile).
// Its height is reserved up front, which is enough to prevent the shift. (A skeleton gated on a "mounted" flag was tried: it removed the
// shift but delayed the first meaningful paint until JavaScript ran, so the median mobile LCP rose from about 1.2 s to 2.2 s.)
// Measured on the live page: the real sign-in form is 481 px (30.06 rem) tall; reserve a little more. (27rem was too small: the card re-centred and shifted.)
const AUTH_MIN_HEIGHT = 'min-h-[30.5rem]'

export default function LoginPage() {
  const router = useRouter()

  useEffect(() => {
    const { data: { subscription } } = supabase.auth.onAuthStateChange((event, session) => {
      if (session) {
        router.push('/')
      }
    })
    return () => subscription.unsubscribe()
  }, [router])

  return (
    <div className="min-h-screen flex items-center justify-center bg-gray-950">
      <div className="w-full max-w-sm p-8 rounded-2xl border border-white/10 bg-gray-900">
        <div className="mb-8 text-center">
          <h1 className="text-2xl font-bold text-white tracking-tight">JARVIS</h1>
          <p className="text-sm text-gray-400 mt-1">Your personal AI</p>
        </div>
        <div className={AUTH_MIN_HEIGHT}>
            <Auth
              supabaseClient={supabase}
              appearance={{
                theme: ThemeSupa,
                // 44 px minimum tap targets: the form's own links were 20 px tall and its buttons 43 px.
                className: { anchor: 'flex min-h-[44px] items-center justify-center', button: 'min-h-[44px]' },
                variables: {
                  default: {
                    colors: {
                      // AA contrast: white on #2563eb = 5.2:1 (was #3b82f6 = 3.7:1); light grey text on the dark card.
                      brand: '#2563eb',
                      brandAccent: '#1d4ed8',
                      inputBackground: '#111827',
                      inputBorder: '#4b5563',
                      inputText: '#f9fafb',
                      inputPlaceholder: '#9ca3af',
                      inputLabelText: '#d1d5db',
                      messageText: '#d1d5db',
                      anchorTextColor: '#93c5fd',
                      anchorTextHoverColor: '#bfdbfe',
                      defaultButtonText: '#f9fafb',
                      defaultButtonBackground: '#1f2937',
                      defaultButtonBorder: '#4b5563',
                    },
                    space: { buttonPadding: '12px 15px', inputPadding: '12px 15px' },
                  },
                },
              }}
              theme="dark"
              providers={['google']}
              redirectTo={typeof window !== 'undefined' ? `${window.location.origin}/` : '/'}
            />
        </div>
      </div>
    </div>
  )
}
