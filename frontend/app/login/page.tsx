'use client'

import { useEffect } from 'react'
import { useRouter } from 'next/navigation'
import { Auth } from '@supabase/auth-ui-react'
import { ThemeSupa } from '@supabase/auth-ui-shared'
import { supabase } from '../../lib/supabase'
import tokens from '../../lib/tokens.json'

const T = tokens.colors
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
    <div className="min-h-screen flex items-center justify-center bg-jarvis-bg">
      <div className="w-full max-w-sm p-8 rounded-2xl border border-jarvis-border bg-jarvis-surface">
        <div className="mb-8 text-center">
          <h1 className="text-title font-semibold text-white tracking-tight">JARVIS</h1>
          <p className="text-sm text-jarvis-muted mt-1">Your personal AI</p>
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
                      // The app's tokens (lib/tokens.json): white on accent 6.3:1, link text 9.6:1, muted 7:1.
                      brand: T.accent,
                      brandAccent: T['accent-dim'],
                      inputBackground: T.bg,
                      inputBorder: T['border-strong'],
                      inputText: T.text,
                      inputPlaceholder: T.muted,
                      inputLabelText: T.text,
                      messageText: T.text,
                      anchorTextColor: T.link,
                      anchorTextHoverColor: T.text,
                      defaultButtonText: T.text,
                      defaultButtonBackground: T.raised,
                      defaultButtonBorder: T['border-strong'],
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
