"""Generic Connections layer: one row per (user, provider) in `connections`, encrypted refresh tokens, Settings status. Google (Gmail, Calendar, Drive) first.

A connection is offered once its credentials are set in the environment and does nothing until the owner connects it. No feature flag.
"""
